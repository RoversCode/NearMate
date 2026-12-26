"""Opt-in, bounded desktop check-ins are UI actions, never assistant messages."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from companion.personal_memory.conversation import MemoryConversation
from companion.personal_memory.service import MemoryConflict, PersonalMemory

from backend.tests.personal_memory.test_background_learning import (
    CARD,
    change,
    turn,
    wait_for,
)
from backend.tests.personal_memory.test_personal_memory_api import URL, action
from backend.tests.personal_memory.test_personal_memory_api import api as _api

api = _api

START = datetime(2026, 3, 4, 12, tzinfo=timezone(timedelta(hours=8)))


def event(m, topic="摄影展", date="2026-03-06", follow=True, status="planned", **more):
    return change(
        m,
        "add",
        text=f"准备参加{topic}",
        details={
            "kind": "event",
            "topic": topic,
            "event_date": date,
            "status": status,
            "follow_up": follow,
            **more,
        },
    )["entries"][0]


def claim(m):
    return m.claim_care(CARD, m.snapshot(CARD)["revision"])


def test_explicit_dual_opt_in_and_cooldown_survive_restart_without_extra_llm_calls(tmp_path):
    now = [START]
    m = PersonalMemory(tmp_path, now=lambda: now[0])
    row = event(m, follow=False)
    now[0] += timedelta(days=1)
    assert claim(m) is None
    change(m, "proactive", enabled=True)
    assert claim(m) is None
    change(m, "follow_up", id=row["id"], enabled=True)
    assert m.snapshot(CARD, pending_only=True)["care_available"]
    assert "摄影展" not in str(m.snapshot(CARD, pending_only=True))
    picked = claim(m)
    assert picked["id"] == row["id"] and "摄影展" in picked["question"]
    assert claim(m) is None
    m.close()
    m = PersonalMemory(tmp_path, now=lambda: now[0])
    now[0] += timedelta(days=2)
    assert claim(m) is None
    assert m.snapshot(CARD)["entries"][0]["contacted_at"]
    assert not m.snapshot(CARD)["suggestions"]


def test_even_an_important_record_cannot_bypass_quiet_hours_day_cooldown_and_recall(tmp_path):
    now = [START]
    m = PersonalMemory(tmp_path, now=lambda: now[0])
    event(m, "舞蹈比赛", important=True)
    event(m, "六月试音", "2026-03-07")
    change(m, "proactive", enabled=True)
    assert not claim(m)
    for hour in [8, 21, 23]:
        now[0] = (START + timedelta(days=1)).replace(hour=hour)
        assert not claim(m)
    now[0] = START + timedelta(days=1)
    change(m, "recall", enabled=False)
    assert not claim(m)
    change(m, "recall", enabled=True)
    assert "舞蹈比赛" in claim(m)["question"]
    now[0] += timedelta(hours=23)
    assert not claim(m)
    now[0] += timedelta(hours=1)
    assert "六月试音" in claim(m)["question"]


@pytest.mark.parametrize(
    "status,date,days,allowed",
    [
        ("planned", None, 3, False),
        ("ongoing", None, 1, False),
        ("ongoing", None, 3, True),
        ("ongoing", None, 25, False),
        ("planned", "2026-03-05", 10, False),
        ("planned", "2026-03-05", 2, True),
        ("planned", "2026-03-04", 0, False),
    ],
)
def test_no_assumptions_when_event_is_old_immediate_or_undated(tmp_path, status, date, days, allowed):
    now = [START]
    m = PersonalMemory(tmp_path, now=lambda: now[0])
    event(m, date=date, status=status)
    change(m, "proactive", enabled=True)
    now[0] += timedelta(days=days)
    result = claim(m)
    assert bool(result) == allowed
    if result:
        assert all(word not in result["question"] for word in ["恭喜", "完成了", "失败", "成功"])


def test_pending_conflicts_explicit_boundaries_and_new_input_take_precedence(tmp_path):
    now = [START]
    m = PersonalMemory(tmp_path, now=lambda: now[0])
    event(m)
    change(m, "proactive", enabled=True)
    now[0] += timedelta(days=1)
    m.suggest(CARD, "我喜欢喝咖啡")
    assert not claim(m)
    change(m, "dismiss", id=m.snapshot(CARD)["suggestions"][0]["id"])
    assert m.snapshot(CARD)["care_available"]
    change(m, "suggestions", enabled=False)
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "这件事先别问，等我自己提吧", 1)
    assert not claim(m)
    now[0] += timedelta(days=1)
    assert not claim(m)
    m.close()
    m = PersonalMemory(tmp_path, now=lambda: now[0])
    change(
        m, "add", text="摄影展先别主动问，等我自己说", details={"kind": "interaction", "topic": "摄影展"}
    )
    assert not claim(m)


def test_llm_cannot_grant_permission_or_schedule_a_reminder(tmp_path):
    now = [START]

    def proposed(batch):
        return json.dumps(
            {
                "items": [
                    {
                        "kind": "event",
                        "topic": "上台演讲",
                        "text": "下周五上台演讲",
                        "event_date": "2026-03-06",
                        "follow_up": True,
                        "status": "planned",
                        "evidence": [{"n": 1, "quote": "上台演讲"}],
                    }
                ]
            }
        )

    m = PersonalMemory(tmp_path, extractor=proposed, now=lambda: now[0])
    try:
        change(m, "proactive", enabled=True)
        change(m, "online", enabled=True)
        turn(MemoryConversation(m, lambda: CARD), "下周五上台演讲", 1)
        m.flush(CARD)
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        item = m.snapshot(CARD)["suggestions"][0]
        assert not item["details"]["follow_up"]
        change(m, "confirm", id=item["id"])
        now[0] += timedelta(days=1)
        assert not claim(m)
    finally:
        m.close()


def test_claim_is_atomic_rechecks_role_and_unavailable_after_close(tmp_path):
    now = [START]
    active = ["other"]
    m = PersonalMemory(tmp_path, now=lambda: now[0], active_card=lambda: active[0])
    event(m)
    change(m, "proactive", enabled=True)
    now[0] += timedelta(days=1)
    version = m.snapshot(CARD)["revision"]
    with pytest.raises(MemoryConflict):
        m.claim_care(CARD, version)
    active[0] = CARD

    def check(_):
        try:
            return m.claim_care(CARD, version)
        except MemoryConflict:
            return None

    with ThreadPoolExecutor(6) as pool:
        assert sum(bool(item) for item in pool.map(check, range(6))) == 1
    with pytest.raises(MemoryConflict):
        m.claim_care(CARD, version)
    m.close()
    assert not claim(m)


def test_desktop_can_only_claim_after_grant_and_no_passive_read_discloses_the_event(api):
    client, m, _card = api
    now = [START]
    m._now = lambda: now[0]
    s = client.get(URL).json()
    s = action(client, s, "proactive", enabled=True).json()
    s = action(
        client,
        s,
        "add",
        text="我周五要去北京演讲",
        details={
            "topic": "演讲",
            "kind": "event",
            "event_date": "2026-03-06",
            "status": "planned",
            "follow_up": True,
        },
    ).json()
    now[0] += timedelta(days=1)
    endpoint = URL + "?pending_only=true"
    response = client.get(endpoint)
    assert response.json()["care_available"] and "演讲" not in response.text
    data = {"card_id": s["card_id"], "revision": s["revision"], "action": "check_in"}
    response = client.post(endpoint, json=data)
    assert response.status_code == 200 and "演讲" in response.json()["care"]["question"]
    assert "北京" not in response.text and "entries" not in response.json()
    assert response.headers["cache-control"] == "no-store"
    assert client.post(endpoint, json=data).status_code == 409
    assert "演讲" not in client.get(endpoint).text
