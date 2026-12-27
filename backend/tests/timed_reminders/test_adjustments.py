"""Event times belong to the reminder. Suggestions never carry write authority."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from companion.foreground_tools.timed_reminders.execution import (
    TimedReminderToolExecutor,
)
from companion.foreground_tools.timed_reminders.schemas import (
    timed_reminder_tool_schemas,
)
from companion.llm.foreground_models import ForegroundToolCall
from companion.realtime.timed_reminder_runtime_event_handler import (
    TimedReminderRuntimeEventHandler,
)
from companion.timed_reminders.repository import (
    InvalidTimedReminder,
    TimedReminderRepository,
    TimedReminderStateConflict,
)
from companion.timed_reminders.service import TimedReminderService

from backend.tests.timed_reminders.test_api import _client
from backend.tests.timed_reminders.test_foreground_tools import _RecordingReminderBroker

ZONE = timezone(timedelta(hours=8))
NOW = datetime(2026, 9, 3, 15, tzinfo=ZONE)
START = NOW.replace(hour=17)
NEW = START + timedelta(hours=1)
TEN = timedelta(minutes=10)
DATA = {"content": "项目会", "trigger_at": (START - TEN).isoformat(), "event_at": START.isoformat()}
PATH = "/api/timed-reminders"


def make_service():
    events, wake, clock = [], [], [NOW]

    async def publish(e):
        events.append(e)

    service = TimedReminderService(
        repository=TimedReminderRepository(runtime_id="runtime"),
        broadcast_snapshot=publish,
        now=lambda: clock[0],
    )
    service.bind_schedule_changed(lambda: wake.append(True))
    return service, events, wake, clock


async def settle_broadcast():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_create_tool_keeps_event_time_through_commit_and_main_process():
    schema = timed_reminder_tool_schemas(())[0]["function"]["parameters"]
    assert "event_at" in schema["properties"]
    broker = _RecordingReminderBroker()
    executor = TimedReminderToolExecutor(broker)
    result = executor.prepare(
        tool_call=ForegroundToolCall(tool_call_id="test", name="create_timed_reminder", arguments=DATA),
        timed_reminders=(),
    )
    assert result["state"] == "accepted"
    action = executor.take_reservation(result["resource_id"]).action
    assert action.accept() and action.commit_enqueued() and action.run_after_commit()
    service, *_ = make_service()
    handler = TimedReminderRuntimeEventHandler(service=service, result_handler=None)
    _, op, args = broker.submissions[0]
    res = await handler._execute(op, args)
    assert res["state"] == "created"
    item = service.snapshot().active[0]
    assert item.event_at == START and item.trigger_at == START - TEN
    assert "event_at" not in item.to_payload()


@pytest.mark.parametrize("lead", [0, 10, 45, 70])
async def test_schedule_asks_first_applies_once_and_only_rings_at_new_offset(lead):
    service, events, wake, clock = make_service()
    delta = timedelta(minutes=lead)
    old = (await service.create(content="项目会", trigger_at=START - delta, event_at=START)).reminder
    s = service.snapshot()
    offer = service.offer_adjustment(s, old, event_at=START, new_event_at=NEW)
    assert offer and service.snapshot().active == (old,)
    assert service.snapshot().revision > s.revision
    await settle_broadcast()
    payload = events[-1]["payload"]["adjustment"]
    assert payload["id"] == offer.id and payload["reminder_id"] == old.reminder_id
    assert datetime.fromisoformat(payload["new_trigger_at"]) == NEW - delta
    assert len(wake) == 1
    changed = service.decide_adjustment(offer.id, accept=True)
    assert changed.trigger_at == NEW - delta and changed.event_at == NEW
    assert changed.reminder_id == old.reminder_id
    await settle_broadcast()
    assert len(wake) == 2 and "adjustment" not in events[-1]["payload"]
    with pytest.raises(TimedReminderStateConflict):
        service.decide_adjustment(offer.id, accept=True)
    clock[0] = START - delta
    assert await service.activate_due() == ()
    clock[0] = NEW - delta
    assert len(await service.activate_due()) == 1 and not await service.activate_due()


@pytest.mark.parametrize("action", ["cancel", "update", "rename", "ring", "elapsed", "veto", "replace"])
async def test_no_stale_authorization(action):
    service, _, _, clock = make_service()
    old = (await service.create(content="项目会", trigger_at=START - TEN, event_at=START)).reminder
    s = service.snapshot()
    offer = service.offer_adjustment(s, old, event_at=START, new_event_at=NEW)
    rid = old.reminder_id
    if action == "cancel":
        await service.cancel(rid)
    elif action == "update":
        await service.update(rid, trigger_at=START - TEN * 2)
    elif action == "rename":
        await service.update(rid, content="散步")
    elif action == "veto":
        assert service.decide_adjustment(offer.id, accept=False) is None
    elif action == "replace":
        service.withdraw_adjustment()
        service.offer_adjustment(service.snapshot(), old, event_at=START, new_event_at=NEW + TEN)
    else:
        clock[0] = START - TEN
        if action == "ring":
            await service.activate_due()
    with pytest.raises(TimedReminderStateConflict):
        service.decide_adjustment(offer.id, accept=True)
    assert all(x.trigger_at != NEW - TEN for x in service.snapshot().active)
    assert service.offer_adjustment(s, old, event_at=START, new_event_at=NEW) is None
    await settle_broadcast()


async def test_no_conflicting_past_or_duplicate_suggestions():
    service, *_ = make_service()
    old = (await service.create(content="项目会", trigger_at=START - TEN, event_at=START)).reminder
    await service.create(content="项目会", trigger_at=NEW - TEN)
    s = service.snapshot()
    for origin, target in [(START, START), (START, NOW + TEN), (START, NEW), (START + TEN, NEW + TEN)]:
        assert not service.offer_adjustment(s, old, event_at=origin, new_event_at=target)
    assert service.snapshot() == s
    with pytest.raises(InvalidTimedReminder):
        await service.create(content="会", trigger_at=START, event_at=START - TEN)
    with pytest.raises(InvalidTimedReminder):
        await service.create(content="会", delay_seconds=100, event_at=START)


def test_card_uses_opaque_one_shot_decision_and_never_accepts_client_time():
    client, service = _client()
    with client:
        res = client.post(PATH, json=DATA)
        assert res.status_code == 201
        s = service.snapshot()
        offer = service.offer_adjustment(s, s.active[0], event_at=START, new_event_at=NEW)
        payload = client.get(PATH).json()
        assert payload["adjustment"]["id"] == offer.id
        decision = {"id": offer.id, "accept": True}
        for extra in [{"trigger_at": "2026-09-03T23:30:00Z"}, {"accept": "true"}, {"reminder_id": "wrong"}]:
            assert client.post(PATH + "/adjustment", json={**decision, **extra}).status_code == 422
        assert service.snapshot().active[0].trigger_at == START - TEN
        ok = client.post(PATH + "/adjustment", json=decision)
        assert ok.status_code == 200
        assert datetime.fromisoformat(ok.json()["reminder"]["trigger_at"]) == NEW - TEN
        assert client.post(PATH + "/adjustment", json=decision).status_code == 409
        assert "adjustment" not in client.get(PATH).json()


@pytest.mark.parametrize(
    "text,blocked",
    [
        ("明天的项目会挪到下午六点了。", True),
        ("会议提前到四点了，提醒别动。", True),
        ("把下午五点的项目会提醒改到六点。", False),
    ],
)
def test_an_event_announcement_is_not_authority_to_modify_an_alarm_even_if_chat_tries(text, blocked):
    from backend.tests.timed_reminders.test_foreground_tools import _reminder

    broker = _RecordingReminderBroker()
    executor = TimedReminderToolExecutor(broker)
    call = ForegroundToolCall(
        tool_call_id="1",
        name="manage_timed_reminder",
        arguments={"action": "update", "reminder_id": "reminder-a", "trigger_at": NEW.isoformat()},
    )
    result = executor.prepare(tool_call=call, timed_reminders=(_reminder(),), user_text=text)
    assert result["state"] == ("rejected" if blocked else "accepted")
    assert broker.submissions == []


@pytest.mark.parametrize(
    "text,allowed",
    [
        ("今天下午五点开会。", False),
        ("我明天去面试，时间是早上九点半。", False),
        ("客户刚提醒我说，今天的项目会从五点改到六点。", False),
        ("项目会还是五点吗？", False),
        ("今天五点提醒我开会", True),
        ("提前十分钟叫我一声", True),
        ("十分钟后喊我", True),
        ("设个下午五点的闹钟", True),
        ("五点记得通知我去开会", True),
    ],
)
def test_tool_cannot_turn_an_announcement_into_create(text, allowed):
    executor = TimedReminderToolExecutor(_RecordingReminderBroker())
    call = ForegroundToolCall(tool_call_id="call", name="create_timed_reminder", arguments=DATA)
    result = executor.prepare(tool_call=call, timed_reminders=(), user_text=text)
    assert result["state"] == ("accepted" if allowed else "rejected")


async def test_a_proposed_earlier_reminder_expires_without_ringing_or_moving_original():
    service, events, _, clock = make_service()
    old = (await service.create(content="项目会", trigger_at=START - TEN, event_at=START)).reminder
    earlier = START - timedelta(hours=1)
    offer = service.offer_adjustment(service.snapshot(), old, event_at=START, new_event_at=earlier)
    await settle_broadcast()
    assert service.next_wake_at(NOW) == earlier - TEN
    clock[0] = earlier - TEN
    assert await service.activate_due() == ()
    assert service.snapshot().active == (old,) and service.snapshot().adjustment is None
    assert service.next_wake_at(clock[0]) == START - TEN
    assert "adjustment" not in events[-1]["payload"]
    with pytest.raises(TimedReminderStateConflict):
        service.decide_adjustment(offer.id, accept=True)


async def test_manual_duplicate_created_while_question_visible_retracts_it():
    service, *_ = make_service()
    old = (await service.create(content="项目会", trigger_at=START - TEN, event_at=START)).reminder
    offer = service.offer_adjustment(service.snapshot(), old, event_at=START, new_event_at=NEW)
    await service.create(content="项目会", trigger_at=NEW - TEN)
    assert service.snapshot().adjustment is None
    with pytest.raises(TimedReminderStateConflict):
        service.decide_adjustment(offer.id, accept=True)


async def test_multiple_reschedules_keep_same_lead_then_follow_manual_time_edit():
    service, *_ = make_service()
    row = (await service.create(content="项目会", trigger_at=START - TEN, event_at=START)).reminder
    original_id = row.reminder_id
    for i in (1, 2, 3):
        if i == 3:
            row = (await service.update(original_id, trigger_at=row.event_at - 2 * TEN)).reminder
        new_start = START + timedelta(hours=i)
        offer = service.offer_adjustment(
            service.snapshot(), row, event_at=row.event_at, new_event_at=new_start
        )
        row = service.decide_adjustment(offer.id, accept=True)
        assert row.trigger_at == new_start - (2 if i == 3 else 1) * TEN and row.reminder_id == original_id
    assert len(service.snapshot().active) == 1
    await settle_broadcast()


@pytest.mark.parametrize(
    "previous,answer,expected",
    [
        ("请帮我设个提醒", "想几点提醒你？", True),
        ("明天去面试", "面试是几点？", False),
        ("明天下午提醒我", "已经设好了。", False),
        ("朋友刚提醒我有会", "会议定在几点？", False),
    ],
)
def test_allow_a_time_answer_to_a_direct_request_for_missing_reminder_details(previous, answer, expected):
    from companion.session.context import SessionMessage
    from companion.timed_reminders import intent

    clarification = getattr(intent, "creation_clarification", None)
    assert clarification is not None
    history = (SessionMessage("user", previous), SessionMessage("assistant", answer))
    assert clarification(history, history[1].created_at) == expected
    assert not clarification(history, history[1].created_at + timedelta(hours=1))


@pytest.mark.parametrize(
    "text,action,ok",
    [
        ("嗯嗯。", "update", False),
        ("好的", "update", False),
        ("五点的会议取消了。", "cancel", False),
        ("客户刚提醒我说，今天的项目会从五点改到六点。", "update", False),
        ("取消会议提醒", "cancel", True),
        ("不用再提醒我了", "cancel", True),
        ("不要再提醒了", "dismiss", True),
        ("把提醒修改为明天下午六点", "update", True),
    ],
)
def test_protect_ambiguous_acceptance_while_allowing_explicit_reminder_management(text, action, ok):
    from backend.tests.timed_reminders.test_foreground_tools import _reminder

    executor = TimedReminderToolExecutor(_RecordingReminderBroker())
    args = {"action": action, "reminder_id": "reminder-a"}
    if action == "dismiss":
        args = {"action": action, "reminder_ids": ["reminder-a"]}
    if action == "update":
        args["trigger_at"] = NEW.isoformat()
    call = ForegroundToolCall(tool_call_id="call", name="manage_timed_reminder", arguments=args)
    reminder = _reminder(state="ringing" if action == "dismiss" else "scheduled")
    result = executor.prepare(
        tool_call=call, timed_reminders=(reminder,), timed_reminder_runtime_id="id", user_text=text
    )
    assert result["state"] == ("accepted" if ok else "rejected")


@pytest.mark.parametrize(
    "text,allowed",
    [
        ("不对，改成六点。", True),
        ("下午六点。", True),
        ("今天的项目会从五点改到六点了。", False),
        ("不要改提醒", False),
    ],
)
def test_interruption_alone_is_not_approval_of_an_unrelated_write(text, allowed):
    executor = TimedReminderToolExecutor(_RecordingReminderBroker())
    call = ForegroundToolCall(tool_call_id="test", name="create_timed_reminder", arguments=DATA)
    result = executor.prepare(
        tool_call=call, timed_reminders=(), user_text=text, revises_pending_voice=True
    )
    assert result["state"] == ("accepted" if allowed else "rejected")


def test_traditional_wording_is_covered_by_the_same_intent_checks():
    from companion.timed_reminders.intent import can_create, choice, event_only

    assert choice("確認同步提醒。") is True and choice("提醒別動。") is False
    assert can_create("設定一個下午三點的鬧鐘。")
    assert event_only("項目會延後到下午六點了。", "update")
    assert event_only("項目會延後到下午六點了，不用改動提醒。", "update")
