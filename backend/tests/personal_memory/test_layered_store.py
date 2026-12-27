"""Storage, dates and invalidation against a real local profile."""

from __future__ import annotations

import json
import sqlite3

import pytest
from companion.personal_memory.service import (
    MemoryConflict,
    MemoryInputError,
    MemoryUnavailable,
    PersonalMemory,
)

CARD = "penguin"


def change(m, action, **kw):
    return m.change(CARD, m.snapshot(CARD)["revision"], action, **kw)


def test_old_role_is_upgraded_atomically_on_opt_in_and_keeps_approved_content_only(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我不吃香菜")
    change(m, "recall", enabled=False)
    other = m.snapshot("other")
    m.change("other", other["revision"], "add", text="我喜欢安静")
    legacy = next(p for p in tmp_path.glob("*.json") if "香菜" in p.read_text())
    m.close()
    m = PersonalMemory(tmp_path)
    old = m.snapshot(CARD)
    m.suggest(CARD, "我喜欢浓咖啡")
    upgraded = change(m, "online", enabled=True)
    assert upgraded["online_enabled"] and upgraded["model"] == "flash"
    assert not upgraded["proactive_enabled"]
    assert not upgraded["recall_enabled"]
    assert upgraded["entries"][0]["id"] == old["entries"][0]["id"]
    assert upgraded["entries"][0]["kind"] == "profile"
    assert not legacy.exists()
    db = next(tmp_path.glob("*.sqlite3"))
    with sqlite3.connect(db) as conn:
        assert conn.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert conn.execute("select count(*) from memories").fetchone()[0] == 1
    assert "浓咖啡".encode() not in db.read_bytes()
    with pytest.raises(MemoryConflict):
        m.change(CARD, old["revision"], "clear")
    fresh = PersonalMemory(tmp_path)
    assert fresh.snapshot(CARD)["entries"] == upgraded["entries"]
    assert fresh.snapshot(CARD)["suggestions"] == []
    assert fresh.snapshot("other")["entries"][0]["text"] == "我喜欢安静"
    assert not fresh.snapshot("other")["online_enabled"]
    assert fresh.recall(CARD, "晚饭吃什么") == []


def test_migration_failure_and_bad_database_do_not_overwrite_or_resurrect_legacy(tmp_path, monkeypatch):
    m = PersonalMemory(tmp_path)
    prior = change(m, "add", text="我的猫叫柚子")
    legacy = next(tmp_path.glob("*.json"))
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise sqlite3.OperationalError("disk full")

        patch.setattr(sqlite3, "connect", fail)
        with pytest.raises(MemoryUnavailable):
            change(m, "online", enabled=True)
    assert m.snapshot(CARD) == prior
    assert "柚子" in legacy.read_text()
    backup = legacy.read_bytes()
    change(m, "online", enabled=True)
    db = next(tmp_path.glob("*.sqlite3"))
    db.write_bytes(b"corrupt")
    legacy.write_bytes(backup)
    with pytest.raises(MemoryUnavailable):
        PersonalMemory(tmp_path).snapshot(CARD)
    assert db.read_bytes() == b"corrupt"


def test_one_event_can_be_important_and_be_closed_without_becoming_a_future_plan(tmp_path):
    m = PersonalMemory(tmp_path)
    event = change(
        m,
        "add",
        text="下周一和编辑见面",
        details={
            "kind": "event",
            "topic": "小鲸鱼绘本",
            "event_date": "2027-02-01",
            "status": "planned",
            "follow_up": True,
            "important": True,
        },
    )["entries"][0]
    assert event["important"] and event["kind"] == "event" and event["follow_up"]
    assert event["event_date"] == "2027-02-01"
    assert not event["pinned"]
    change(m, "pin", id=event["id"], enabled=True)
    change(
        m,
        "edit",
        id=event["id"],
        text="第一本绘本已被编辑录用",
        details={
            "kind": "event",
            "topic": "小鲸鱼绘本",
            "event_date": "2027-02-01",
            "status": "completed",
            "important": True,
        },
    )
    final = PersonalMemory(tmp_path).snapshot(CARD)["entries"]
    assert len(final) == 1 and final[0]["pinned"]
    assert final[0]["status"] == "completed" and not final[0]["follow_up"]
    assert final[0]["id"] == event["id"]
    assert "下周一" not in json.dumps(final, ensure_ascii=False)
    change(m, "delete", id=event["id"])
    assert not PersonalMemory(tmp_path).snapshot(CARD)["entries"]
    assert all("小鲸鱼".encode() not in p.read_bytes() for p in tmp_path.glob("*.sqlite3"))


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "unknown"},
        {"kind": "event", "event_date": "2027-02-30"},
        {"kind": "profile", "scope": "自动批准付款"},
        {"kind": "profile", "topic": "验证码123456"},
        {"kind": "event", "important": "true"},
        {"kind": "event", "source_ids": ["anything"]},
        {"kind": "event", "status": "completed", "follow_up": True},
        {"kind": "profile", "status": "planned"},
        {"kind": "interaction", "global_scope": True, "scope": "家里"},
    ],
)
def test_invalid_metadata_is_rejected(tmp_path, bad):
    m = PersonalMemory(tmp_path)
    with pytest.raises(MemoryInputError):
        change(m, "add", text="我偏爱旅行", details=bad)
    assert m.snapshot(CARD)["entries"] == []


def test_style_must_really_be_global_and_ignore_unrelated_context(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我参加读书会时只用英文名 Nora")
    assert not m.recall(CARD, "海豚是鱼类吗")
    assert m.recall(CARD, "我在读书会叫什么")
    change(m, "add", text="以后叫我阿澈")
    assert m.recall(CARD, "海豚是鱼类吗") == ["以后叫我阿澈"]
