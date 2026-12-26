from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from companion.personal_memory.service import (
    MemoryConflict,
    MemoryInputError,
    MemoryUnavailable,
    PersonalMemory,
)

ROLE = "role-a"
TEA = "我喜欢喝龙井茶"


def change(service, action, card=ROLE, **kwargs):
    return service.change(card, service.snapshot(card)["revision"], action, **kwargs)


def test_pending_only_in_ram_not_recalled_or_saved_with_unrelated_entry(tmp_path):
    mem = PersonalMemory(tmp_path)
    mem.suggest(ROLE, TEA)
    pending = mem.snapshot(ROLE)
    assert [row["text"] for row in pending["suggestions"]] == [TEA]
    assert pending["entries"] == []
    assert not list(tmp_path.rglob("*"))
    assert not mem.recall(ROLE, "我喜欢喝什么茶")
    change(mem, "add", text="我喜欢番茄鸡蛋")
    assert all("龙井" not in p.read_text(encoding="utf-8") for p in tmp_path.glob("*.json"))
    other = PersonalMemory(tmp_path)
    assert not other.snapshot(ROLE)["suggestions"]
    assert len(other.snapshot(ROLE)["entries"]) == 1
    assert not other.recall(ROLE, "如何制作龙井茶")


def test_accept_edited_then_restart_private_scope_update_forget(tmp_path):
    mem = PersonalMemory(tmp_path)
    mem.suggest(ROLE, "我爱喝红茶")
    item = mem.snapshot(ROLE)["suggestions"][0]
    confirmed = change(mem, "confirm", id=item["id"], text=TEA)
    assert confirmed["suggestions"] == []
    assert confirmed["entries"][0]["source"] == "confirmed"
    assert confirmed["entries"][0]["text"] == TEA
    assert not mem.snapshot("role-b")["entries"]
    stored = next(tmp_path.glob("*.json"))
    assert os.name == "nt" or stored.stat().st_mode & 0o077 == 0
    mem = PersonalMemory(tmp_path)
    assert mem.recall(ROLE, "有什么龙井茶推荐") == [TEA]
    assert mem.recall("role-b", "喜欢什么茶") == []
    assert mem.recall(ROLE, "帮我检查编译错误") == []
    assert "entries" not in mem.snapshot(ROLE, pending_only=True)
    id = confirmed["entries"][0]["id"]
    change(mem, "edit", id=id, text="我喜欢乌龙茶")
    assert mem.recall(ROLE, "你还记得我的喜好吗") == ["我喜欢乌龙茶"]
    change(mem, "delete", id=id)
    assert not PersonalMemory(tmp_path).snapshot(ROLE)["entries"]


def test_ignore_suppresses_repeated_same_suggestion_during_session_and_disable_is_per_role(tmp_path):
    mem = PersonalMemory(tmp_path)
    mem.suggest(ROLE, TEA + "。")
    mem.suggest(ROLE, TEA)
    assert len(mem.snapshot(ROLE)["suggestions"]) == 1
    change(mem, "dismiss", id=mem.snapshot(ROLE)["suggestions"][0]["id"])
    mem.suggest(ROLE, TEA + "!")
    assert not mem.snapshot(ROLE)["suggestions"]
    assert not list(tmp_path.iterdir())
    mem.suggest(ROLE, "我喜欢骑自行车")
    assert not change(mem, "suggestions", enabled=False)["suggestions"]
    mem = PersonalMemory(tmp_path)
    mem.suggest(ROLE, TEA)
    mem.suggest("role-b", TEA)
    assert not mem.snapshot(ROLE)["suggestions"]
    assert len(mem.snapshot("role-b")["suggestions"]) == 1
    change(mem, "add", text="请用简短的中文回答")
    assert mem.recall(ROLE, "你好")
    change(mem, "recall", enabled=False)
    assert not PersonalMemory(tmp_path).recall(ROLE, "你好")
    assert mem.snapshot(ROLE)["entries"]


def test_explicit_command_never_base_for_execution_and_no_secret_echo(tmp_path):
    mem = PersonalMemory(tmp_path)
    assert "记住" in mem.execute(ROLE, "请记住，" + TEA)
    mem.execute(ROLE, "记住" + TEA + "。")
    assert mem.snapshot(ROLE)["entries"][0]["source"] == "explicit"
    assert len(mem.snapshot(ROLE)["entries"]) == 1
    assert "1" in mem.execute(ROLE, "你记住了什么？")
    assert "topsecret" not in mem.execute(ROLE, "记住我的密码是topsecret")
    assert len(mem.snapshot(ROLE)["entries"]) == 1
    assert "控制台" in mem.execute(ROLE, "忘记所有记忆")
    assert "控制台" in mem.execute(ROLE, "忘记龙井")
    assert len(mem.snapshot(ROLE)["entries"]) == 1
    assert "忘" in mem.execute(ROLE, "忘记" + TEA)
    assert PersonalMemory(tmp_path).snapshot(ROLE)["entries"] == []


def test_stale_approval_does_not_commit_different_suggestion(tmp_path):
    mem = PersonalMemory(tmp_path)
    mem.suggest(ROLE, TEA)
    old = mem.snapshot(ROLE)
    key = old["suggestions"][0]["id"]
    change(mem, "dismiss", id=key)
    mem.suggest(ROLE, "我喜欢吃苹果")
    with pytest.raises(MemoryConflict):
        mem.change(ROLE, old["revision"], "confirm", id=key)
    with pytest.raises(MemoryConflict):
        change(mem, "confirm", card="role-b", id=key)
    assert not mem.snapshot(ROLE)["entries"]


def test_only_one_concurrent_approval_from_chat_and_console_is_accepted(tmp_path):
    mem = PersonalMemory(tmp_path)
    mem.suggest(ROLE, TEA)
    snapshot = mem.snapshot(ROLE)

    def confirm(_):
        try:
            mem.change(ROLE, snapshot["revision"], "confirm", id=snapshot["suggestions"][0]["id"])
            return True
        except MemoryConflict:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(confirm, range(24))) == 1
    assert len(mem.snapshot(ROLE)["entries"]) == 1


def test_failed_write_keeps_previous_data_and_pending_suggestion(tmp_path, monkeypatch):
    mem = PersonalMemory(tmp_path)
    change(mem, "add", text=TEA)
    mem.suggest(ROLE, "我喜欢红豆")
    before = mem.snapshot(ROLE)

    def fail(*_):
        raise OSError("full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(MemoryUnavailable):
        change(mem, "confirm", id=before["suggestions"][0]["id"])
    assert mem.snapshot(ROLE) == before
    assert PersonalMemory(tmp_path).snapshot(ROLE)["entries"] == before["entries"]
    assert len(list(tmp_path.iterdir())) == 1


def test_corrupt_file_is_never_overwritten_and_empty_role_is_invalid(tmp_path):
    mem = PersonalMemory(tmp_path)
    with pytest.raises(MemoryInputError):
        mem.snapshot("")
    change(mem, "add", text=TEA)
    file = next(tmp_path.iterdir())
    file.write_text("corrupt")
    broken = PersonalMemory(tmp_path)
    with pytest.raises(MemoryUnavailable):
        broken.snapshot(ROLE)
    assert file.read_text() == "corrupt"


def test_conflicts_are_shown_until_confirmed_and_clear_is_role_scoped(tmp_path):
    mem = PersonalMemory(tmp_path)
    change(mem, "add", text="我喜欢香菜")
    change(mem, "add", card="role-b", text=TEA)
    mem.suggest(ROLE, "我不喜欢香菜")
    result = mem.snapshot(ROLE)
    assert result["suggestions"][0]["replaces"] == "我喜欢香菜"
    assert mem.recall(ROLE, "香菜要不要加") == ["我喜欢香菜"]
    change(mem, "confirm", id=result["suggestions"][0]["id"])
    assert mem.recall(ROLE, "香菜要不要加") == ["我不喜欢香菜"]
    change(mem, "clear")
    assert not mem.snapshot(ROLE)["entries"]
    assert mem.snapshot("role-b")["entries"]


def test_bounded_suggestions_and_context(tmp_path):
    mem = PersonalMemory(tmp_path)
    for i in range(20):
        mem.suggest(ROLE, f"我喜欢第{i}种食物")
        change(mem, "add", text=f"我喜欢第{i}种饮料")
    assert 0 < len(mem.snapshot(ROLE)["suggestions"]) <= 6
    facts = mem.recall(ROLE, "我喜欢喝什么饮料？")
    assert 0 < len(facts) <= 6 and sum(map(len, facts)) <= 480


@pytest.mark.parametrize(
    "query,expected",
    [
        ("晚餐推荐点什么？", {"我不吃香菜"}),
        ("我们中午吃什么好？", {"我不吃香菜"}),
        ("现在想喝点什么，有建议吗？", {TEA}),
        ("我喜欢喝什么茶？", {TEA}),
        ("你还记得我昨天去哪了吗？", set()),
        ("你知道我的口味吗？", {"我不吃香菜", TEA}),
        ("我喜欢吃什么？", {"我不吃香菜"}),
        ("帮我检查这个程序为什么这么吃内存", set()),
        ("我喜欢听什么？", {"我喜欢听爵士乐"}),
    ],
)
def test_only_relevant_preferences_match_across_rephrasing(tmp_path, query, expected):
    mem = PersonalMemory(tmp_path)
    for fact in (TEA, "我不吃香菜", "我喜欢听爵士乐", "我家的猫叫糯米"):
        change(mem, "add", text=fact)
    assert set(mem.recall(ROLE, query)) == expected


def test_nickname_changes_require_visible_replacement(tmp_path):
    mem = PersonalMemory(tmp_path)
    change(mem, "add", text="以后叫我小林")
    mem.suggest(ROLE, "以后叫我小杨吧")
    s = mem.snapshot(ROLE)
    row = s["suggestions"][0]
    assert row["replaces"] == "以后叫我小林"
    assert mem.recall(ROLE, "晚上好") == ["以后叫我小林"]
    change(mem, "confirm", id=row["id"])
    assert mem.recall(ROLE, "晚上好") == ["以后叫我小杨吧"]


def test_query_text_is_tokenized_once_even_at_capacity(tmp_path):
    class Query(str):
        normalized = 0

        def casefold(self):
            self.normalized += 1
            return super().casefold()

    mem = PersonalMemory(tmp_path)
    for number in range(100):
        change(mem, "add", text=f"我喜欢第{number}种饮品")
    query = Query("帮我看看食谱 " * 40 + "推荐什么饮品")
    assert mem.recall(ROLE, query)
    assert query.normalized <= 1
    with pytest.raises(MemoryInputError):
        change(mem, "add", text="我喜欢喝冰水")
    assert len(mem.snapshot(ROLE)["entries"]) == 100
