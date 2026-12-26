"""Exercise admission, voice decisions, model output, and reminder commits together."""

import asyncio
import json
from datetime import timedelta
from threading import Event, current_thread
from time import monotonic
from unittest.mock import patch

import pytest
from companion.llm.chat_client import ChatCompletionsClient
from companion.llm.config import LlmSettings
from companion.personal_memory.conversation import MemoryConversation
from companion.personal_memory.extraction import OnlineExtractor
from companion.personal_memory.service import PersonalMemory

from backend.tests.core.test_speech_resume import req
from backend.tests.personal_memory.test_background_learning import CARD, change, turn
from backend.tests.timed_reminders.test_adjustments import (
    NEW,
    NOW,
    START,
    TEN,
    make_service,
)

MOVED = "对了，今天的项目会改到下午六点了。"


def answer(*, ref=1, subject="项目会", when="下午六点", target=NEW, old="", **extra):
    return json.dumps(
        dict(ref=ref, subject=subject, when=when, new_at=target.isoformat(), old=old, **extra),
        ensure_ascii=False,
    )


async def until(condition, timeout=2):
    deadline = monotonic() + timeout
    while monotonic() < deadline and not condition():
        await asyncio.sleep(0.005)
    assert condition()


@pytest.fixture
async def setup(tmp_path):
    fixtures = []

    async def build(
        match, *, start=START, content="项目会", enabled=True, create=True, active=lambda: CARD
    ):
        service, _events, _wake, clock = make_service()
        if create:
            await service.create(content=content, trigger_at=START - TEN, event_at=start)
        settings = LlmSettings(
            credentials={"deepseek": {"base_url": "https://synthetic.invalid/v1", "api_key": "synthetic"}}
        )
        online = OnlineExtractor(lambda: settings)
        assert callable(getattr(online, "match_reminder", None))
        m = PersonalMemory(
            tmp_path / str(len(fixtures)),
            reminders=service,
            match_reminder=match or online.match_reminder,
            now=lambda: clock[0],
            active_card=active,
        )
        fixtures.append(m)
        m.prewarm(CARD)
        if enabled:
            change(m, "online", enabled=True)
        return service, m, MemoryConversation(m, active)

    yield build
    for m in fixtures:
        m.close()


async def test_flash_only_after_settlement_isolated_from_voice_and_no_new_memory(setup):
    started, release = Event(), Event()
    used = []

    def respond(client, **kw):
        used.append((client.model, kw, current_thread().name))
        started.set()
        release.wait(4)
        return answer()

    with patch.object(ChatCompletionsClient, "complete_text", respond):
        service, m, c = await setup(None)
        before = service.snapshot().active[0]
        try:
            first = c.prepare(req(MOVED))
            c.register(first)
            assert not started.is_set()
            m.settle(first.request_id, "这是不该传给改期模型的回复", "completed")
            await until(started.is_set)
            time = monotonic()
            turn(c, "我想换个话题，聊聊音乐吧", 2)
            assert monotonic() - time < 0.1
            assert not service.snapshot().adjustment
        finally:
            release.set()
        await until(lambda: service.snapshot().adjustment)
        assert len(used) == 1
        model, kw, thread = used[0]
        assert model == "deepseek-flash" and thread != current_thread().name
        assert kw["audit_operation"] == "reminder_change"
        msg = str(kw["messages"])
        assert MOVED in msg and "不该传" not in msg and before.reminder_id not in msg
        assert not m.snapshot(CARD)["entries"] and not m.snapshot(CARD)["suggestions"]
        assert service.snapshot().active == (before,)
        assert service.snapshot().adjustment.new_trigger_at == NEW - TEN


@pytest.mark.parametrize("source", ["final_asr", "text_input"])
async def test_accept_only_a_specific_confirmation_using_the_local_voice_action_path(setup, source):
    service, m, c = await setup(lambda _: answer())
    turn(c, MOVED, 1, source=source)
    await until(lambda: service.snapshot().adjustment)
    for text in ("好", "可以", "嗯嗯", "确认同步提醒吗？", "请翻译“确认同步提醒”"):
        assert not c.prepare(req(text, source=source)).foreground_context.get("personal_memory_command")
    request = c.prepare(req("确认同步提醒。", "confirm", source=source))
    assert request.foreground_context["personal_memory_command"]
    assert service.snapshot().active[0].trigger_at == START - TEN
    c.register(request)
    response = c.execute(request)
    assert "17点50分" in response and "10分钟" in response
    assert service.snapshot().active[0].trigger_at == NEW - TEN
    assert not service.snapshot().adjustment
    assert c.execute(request) == response
    assert not m.snapshot(CARD)["entries"]


async def test_revisions_retract_ui_and_invalidate_voice_receipt_even_before_new_result(setup):
    service, m, c = await setup(
        lambda msgs: (
            answer(when="七点", target=NEW + timedelta(hours=1)) if "七点" in str(msgs) else answer()
        )
    )
    turn(c, MOVED, 1)
    await until(lambda: service.snapshot().adjustment)
    stale = c.prepare(req("同步提醒", "outdated"))
    newer = c.prepare(req("不对，改成七点了。", "new"))
    c.register(newer)
    assert not service.snapshot().adjustment
    m.settle("new", "", "completed")
    await until(lambda: service.snapshot().adjustment)
    assert service.snapshot().adjustment.new_trigger_at == NEW + timedelta(hours=1) - TEN
    assert "未" in c.execute(stale)
    assert service.snapshot().active[0].trigger_at == START - TEN
    veto = c.prepare(req("提醒不用改。", "veto"))
    assert "保留" in c.execute(veto)
    assert service.snapshot().adjustment is None and service.snapshot().active[0].trigger_at == START - TEN


@pytest.mark.parametrize(
    "action", ["withdraw", "role", "disable", "cancel", "manual", "newer", "closed", "changed_user"]
)
async def test_stale_inflight_network_result_cannot_ask_or_mutate(setup, action):
    started, release, done = Event(), Event(), Event()
    current = [CARD]

    def matcher(_):
        started.set()
        release.wait(3)
        done.set()
        return answer()

    service, m, c = await setup(matcher, active=lambda: current[0])
    original = service.snapshot().active[0]
    try:
        turn(c, MOVED, 1)
        await until(started.is_set)
        if action == "withdraw":
            m.execute(CARD, "刚才那段别记")
        elif action == "role":
            m.activate("someone-else")
        elif action == "disable":
            change(m, "online", enabled=False)
        elif action == "cancel":
            await service.cancel(original.reminder_id)
        elif action == "manual":
            await service.update(original.reminder_id, content="合同会")
        elif action == "newer":
            turn(c, "项目会取消了。", 2)
        elif action == "changed_user":
            current[0] = "different"
        else:
            m.close()
    finally:
        release.set()
    await until(done.is_set)
    await asyncio.sleep(0.04)
    assert not service.snapshot().adjustment
    assert all(item.trigger_at == START - TEN for item in service.snapshot().active)


@pytest.mark.parametrize(
    "text,kwargs",
    [
        ("嗨，今天下雨吗？", {}),
        ("帮我把项目会的提醒改到下午六点", {}),
        ("假如今天项目会改到下午六点呢？", {}),
        ("项目会可能改到下午六点。", {}),
        ("他说他的项目会改到下午六点了。", {}),
        ("项目会改到几点？", {}),
        ("对了，项目会改到六点了，别动提醒。", {}),
        ("密码是 123456，项目会改到下午六点", {}),
        ("给我翻译这句，项目会改到下午六点。", {}),
        ("项目会取消了", {}),
        ("改成下午六点。", {}),
        (MOVED, {"outcome": "interrupted"}),
        (MOVED, {"source": "system_notice"}),
        (MOVED, {"foreground_context": {"has_base_material_inputs": True}}),
        (MOVED, {"foreground_context": {"revises_pending_voice": True}}),
    ],
)
async def test_no_matching_request_on_ineligible_turns(setup, text, kwargs):
    calls = []
    service, _m, c = await setup(lambda msg: calls.append(msg) or answer())
    turn(c, text, 1, **kwargs)
    await asyncio.sleep(0.035)
    assert not calls and service.snapshot().adjustment is None


@pytest.mark.parametrize("options", [{"enabled": False}, {"create": False}, {"content": "密码是 246810"}])
async def test_no_external_request_without_consent_or_eligible_scheduled_reminders(setup, options):
    calls = []
    service, _m, c = await setup(lambda msg: calls.append(msg) or answer(), **options)
    turn(c, MOVED, 1)
    await asyncio.sleep(0.035)
    assert not calls and not service.snapshot().adjustment


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{}",
        '{"ref":0}',
        answer(ref=2),
        answer(ref=True),
        answer(subject="面试"),
        answer(when="明早"),
        answer(target=NEW + timedelta(days=1)),
        answer(target=NEW + TEN),
        answer(new_trigger_at=NOW.isoformat()),
        answer(target=NEW.replace(tzinfo=None)),
        answer(target=NEW.replace(second=1)),
        answer(old="上午十点"),
    ],
)
async def test_untrusted_response_requires_valid_reference_real_quotes_and_calendar(setup, raw):
    called = Event()
    service, _m, c = await setup(lambda job: called.set() or raw)
    turn(c, MOVED, 1)
    await until(called.is_set)
    await asyncio.sleep(0.025)
    assert service.snapshot().adjustment is None and service.snapshot().active[0].trigger_at == START - TEN


@pytest.mark.parametrize(
    "text,when,new",
    [
        ("项目会推迟半小时。", "半小时", START + TEN * 3),
        ("项目会提前到下午四点半了。", "下午四点半", START - TEN * 3),
        ("今天的项目会改到明天上午九点。", "明天上午九点", NEW.replace(hour=9) + timedelta(days=1)),
        (
            "项目会改到明天凌晨零点零五分。",
            "明天凌晨零点零五分",
            NEW.replace(hour=0, minute=5) + timedelta(days=1),
        ),
        ("项目会改到18:30了", "18:30", NEW + TEN * 3),
    ],
)
async def test_calendar_and_relative_changes(setup, text, when, new):
    service, _m, c = await setup(lambda job: answer(when=when, target=new))
    turn(c, text, 1)
    await until(lambda: service.snapshot().adjustment)
    assert service.snapshot().adjustment.new_trigger_at == new - TEN


async def test_legacy_alarm_requires_old_time_evidence_for_inferred_lead(setup):
    call = Event()

    def respond(job):
        call.set()
        return answer(old="下午五点")

    service, _m, c = await setup(respond, start=None)
    turn(c, MOVED, 1)
    await until(call.is_set)
    await asyncio.sleep(0.02)
    assert not service.snapshot().adjustment
    turn(c, "项目会从下午五点改到下午六点。", 2)
    await until(lambda: service.snapshot().adjustment)
    assert service.snapshot().adjustment.new_trigger_at == NEW - TEN


async def test_ambiguous_meetings_are_not_disambiguated_by_model_guess(setup):
    service, _m, c = await setup(lambda _: answer(subject="会议"), content="开项目会议")
    await service.create(content="招聘会议", trigger_at=NEW + TEN, event_at=NEW + TEN * 2)
    turn(c, "会议改到下午六点了。", 1)
    await asyncio.sleep(0.06)
    assert service.snapshot().adjustment is None


@pytest.mark.parametrize(
    "text,when,target",
    [
        ("小李的项目会改到六点了，跟我无关。", "六点", NEW),
        ("明天的项目会挪到下午六点了。", "下午六点", NEW + timedelta(days=1)),
        ("刚看到消息，项目会推迟到晚上七点，后来又说时间不变。", "晚上七点", NEW + timedelta(hours=1)),
        ("下午六点的项目会改到晚上七点。", "晚上七点", NEW + timedelta(hours=1)),
        ("项目会从四点改到了晚六点。", "晚六点", NEW),
        ("今天的项目会从五点改到下午六点，哦，是七点。", "下午六点", NEW),
        ("我的项目会改到了下午六点，我同事的会还要晚一小时。", "一小时", NEW),
    ],
)
async def test_verify_origin_person_and_final_version_even_if_flash_is_confident(setup, text, when, target):
    service, _m, c = await setup(lambda _: answer(when=when, target=target))
    turn(c, text, 1)
    await asyncio.sleep(0.05)
    assert service.snapshot().adjustment is None


@pytest.mark.parametrize(
    "title,text,when,target",
    [
        ("高铁", "我的高铁改签到下午六点了。", "下午六点", NEW),
        ("项目会", "今天的项目会改到明天同一时间。", "明天同一时间", START + timedelta(days=1)),
    ],
)
async def test_rebooking_and_same_time_next_day(setup, title, text, when, target):
    service, _m, c = await setup(lambda _: answer(subject=title, when=when, target=target), content=title)
    turn(c, text, 1)
    await until(lambda: service.snapshot().adjustment, 0.35)
    assert service.snapshot().adjustment.new_trigger_at == target - TEN


async def test_voice_bridge_waits_for_release_allows_user_to_interrupt_and_keeps_approval_local(setup):
    from backend.tests.personal_memory.test_personal_memory_conversation import (
        turn as speak,
    )

    service, m, c = await setup(lambda _: answer())
    turn(c, MOVED, 1)
    await until(lambda: service.snapshot().adjustment)
    assert speak(m, "确认同步提醒。", decisions=("wait", "superseded"), identity="2") == ""
    assert service.snapshot().active[0].trigger_at == START - TEN
    assert "17点50分" in speak(m, "确认同步提醒。", decisions=("wait", "allow"), identity="3")
    assert service.snapshot().active[0].trigger_at == NEW - TEN


async def test_disabling_sync_retracts_offer_and_ignores_late_voice_permission(setup):
    calls = []
    service, m, c = await setup(lambda job: calls.append(job) or answer())
    turn(c, MOVED, 1)
    await until(lambda: service.snapshot().adjustment)
    change(m, "reminder_sync", enabled=False)
    assert not service.snapshot().adjustment
    turn(c, MOVED, 2)
    await asyncio.sleep(0.03)
    assert len(calls) == 1
    stale = c.prepare(req("确认同步提醒。", "late"))
    assert stale.foreground_context["personal_memory_command"] and "未" in c.execute(stale)
    assert service.snapshot().active[0].trigger_at == START - TEN


async def test_declining_while_matching_or_repeating_turn_settlement_does_not_reask(setup):
    calls = []
    service, m, c = await setup(lambda job: calls.append(job) or answer())
    turn(c, MOVED, 1)
    await until(lambda: service.snapshot().adjustment)
    service.decide_adjustment(service.snapshot().adjustment.id, accept=False)
    m.settle("1", "", "completed")
    turn(c, MOVED, 2)
    await asyncio.sleep(0.04)
    assert len(calls) == 1 and not service.snapshot().adjustment


async def test_only_approved_unique_same_day_memory_can_recover_old_start_without_sending_its_text(setup):
    jobs = []
    service, m, c = await setup(lambda job: jobs.append(job) or answer(), start=None)
    change(
        m,
        "add",
        text="我下午五点开项目会，准备内部方案",
        details={
            "topic": "项目会",
            "status": "planned",
            "kind": "event",
            "event_date": START.date().isoformat(),
        },
    )
    turn(c, MOVED, 1)
    await until(lambda: service.snapshot().adjustment, 0.4)
    assert service.snapshot().adjustment.new_trigger_at == NEW - TEN
    assert "内部方案" not in str(jobs) and "17:00" in str(jobs)
    assert m.snapshot(CARD)["entries"][0]["text"] == "我下午五点开项目会，准备内部方案"


@pytest.mark.parametrize(
    "variant", ["disabled", "ambiguous", "yesterday", "different", "completed", "no_date"]
)
async def test_do_not_invent_offset_from_inapplicable_memory(setup, variant):
    service, m, c = await setup(lambda job: answer(), start=None)
    topic = "部门会" if variant == "different" else "项目会"
    day = START.date() - timedelta(days=int(variant == "yesterday"))
    for clock in ["五", "六"] if variant == "ambiguous" else ["五"]:
        change(
            m,
            "add",
            text=f"我下午{clock}点开{topic}",
            details={
                "kind": "event",
                "topic": topic,
                "status": "completed" if variant == "completed" else "planned",
                "event_date": None if variant == "no_date" else day.isoformat(),
            },
        )
    if variant == "disabled":
        change(m, "recall", enabled=False)
    turn(c, MOVED, 1)
    await asyncio.sleep(0.045)
    assert service.snapshot().adjustment is None


@pytest.mark.parametrize("text", ["今天的项目会改到下午六点", "下午五点的项目会改到下午六点了"])
async def test_explicit_original_day_or_clock_can_disambiguate_identical_meetings(setup, text):
    service, _m, c = await setup(lambda job: answer())
    second = START + timedelta(days=1) if "今天" in text else START + timedelta(hours=2)
    await service.create(content="项目会", trigger_at=second - TEN, event_at=second)
    turn(c, text, 1)
    await until(lambda: service.snapshot().adjustment, 0.4)
    assert service.snapshot().adjustment.original.event_at == START


async def test_reminder_independent_from_storing_or_dismissing_the_memory(setup):
    service, m, c = await setup(lambda job: answer())
    turn(c, MOVED, 1)
    await until(lambda: service.snapshot().adjustment)
    action = service.snapshot().adjustment
    change(
        m,
        "add",
        text="今天下午六点开项目会",
        details={"kind": "event", "topic": "项目会", "status": "planned"},
    )
    assert (
        service.snapshot().active[0].trigger_at == START - TEN and service.snapshot().adjustment == action
    )
    service.decide_adjustment(action.id, accept=False)
    assert m.snapshot(CARD)["entries"][0]["text"] == "今天下午六点开项目会"


@pytest.mark.parametrize(
    "content,text,subject,when,new",
    [
        ("牙科复诊", "复诊改到明早九点。", "复诊", "明早九点", NEW.replace(hour=9) + timedelta(days=1)),
        ("周会", "上周的周会从五点改到了六点。", "周会", "六点", NEW),
        ("部门会", "我想把部门会改到下午六点，还没通知任何人。", "部门会", "下午六点", NEW),
        ("设计评审会", "产品评审会改到晚上七点了。", "产品评审会", "晚上七点", NEW + timedelta(hours=1)),
        ("试讲", "昨天的试讲改到晚上七点了。", "试讲", "晚上七点", NEW + timedelta(hours=1)),
    ],
)
async def test_conflicting_title_health_or_past_date_never_prompt(setup, content, text, subject, when, new):
    calls = []
    service, _, c = await setup(
        lambda msg: calls.append(msg) or answer(subject=subject, when=when, target=new), content=content
    )
    turn(c, text, 1)
    await asyncio.sleep(0.05)
    assert not service.snapshot().adjustment
    if "复诊" in text:
        assert not calls


@pytest.mark.parametrize(
    "content,text,subject,when,new",
    [
        ("排练", "今天排练要晚半小时。", "排练", "半小时", START + TEN * 3),
        ("项目会", "会议从17:00改到18:00。", "项目会", "18:00", NEW),
        ("同事聚餐", "同事聚餐改到晚上七点半。", "同事聚餐", "晚上七点半", NEW + timedelta(minutes=90)),
    ],
)
async def test_time_with_generic_title_and_known_activity(setup, content, text, subject, when, new):
    service, _, c = await setup(lambda _: answer(subject=subject, when=when, target=new), content=content)
    turn(c, text, 1)
    await until(lambda: service.snapshot().adjustment, 0.5)
    assert service.snapshot().adjustment.new_trigger_at == new - TEN


@pytest.mark.parametrize("reply", ["下午六点。", "那就改到下午六点", "改成下午六点吧"])
async def test_collects_an_adjacent_time_after_an_incomplete_update(setup, reply):
    jobs = []
    service, _, c = await setup(lambda job: jobs.append(job) or answer())
    turn(c, "今天的项目会改期了。", 1, "改到几点了？")
    await asyncio.sleep(0.02)
    assert not jobs
    turn(c, reply, 2)
    await until(lambda: service.snapshot().adjustment, 0.5)
    assert len(jobs) == 1 and "今天的项目会改期了。" in str(jobs)
    assert service.snapshot().adjustment.new_trigger_at == NEW - TEN


@pytest.mark.parametrize(
    "middle,reply",
    [
        ("先说其他事情。", "下午六点。"),
        ("", "下午六点我去跑步。"),
        ("", "可能是下午六点。"),
        ("", "下午六点？"),
        ("", "改到下午六点是假设。"),
        ("不对，取消了。", "下午六点。"),
    ],
)
async def test_incomplete_update_does_not_borrow_an_unrelated_time(setup, middle, reply):
    jobs = []
    service, _, c = await setup(lambda job: jobs.append(job) or answer())
    turn(c, "项目会改期了。", 1, "改到几点？")
    if middle:
        turn(c, middle, 2)
    turn(c, reply, 3)
    await asyncio.sleep(0.04)
    assert service.snapshot().adjustment is None and not jobs


@pytest.mark.parametrize(
    "middle,options",
    [
        ("我去牙科复诊", {}),
        ("看这个文档", {"foreground_context": {"has_material_inputs": True}}),
        ("记住我喜欢看漫画", {}),
    ],
)
async def test_skipped_intervening_turn_ends_a_missing_time_prompt(setup, middle, options):
    jobs = []
    service, _, c = await setup(lambda job: jobs.append(job) or answer())
    turn(c, "项目会改期了。", 1, "什么时候？")
    turn(c, middle, 2, **options)
    turn(c, "下午六点。", 3)
    await asyncio.sleep(0.05)
    assert not jobs and service.snapshot().adjustment is None


async def test_latest_adjacent_correction_wins_while_the_first_flash_request_is_in_flight(setup):
    first, release = Event(), Event()
    jobs = []

    def responding(messages):
        jobs.append(messages)
        if len(jobs) == 1:
            first.set()
            release.wait(3)
            return answer()
        return answer(when="七点", target=NEW + timedelta(hours=1))

    service, _, c = await setup(responding)
    try:
        turn(c, MOVED, 1)
        await until(first.is_set)
        turn(c, "不对，改成七点了。", 2)
    finally:
        release.set()
    await until(lambda: service.snapshot().adjustment)
    assert len(jobs) == 2 and service.snapshot().adjustment.new_trigger_at == NEW + timedelta(hours=1) - TEN
    assert service.snapshot().active[0].trigger_at == START - TEN


@pytest.mark.parametrize(
    "text,body",
    [
        ("今天的项目會改到下午六點了。", "项目会"),
        ("今天的項目會改到下午六點了。", "參加項目會議"),
        ("項目會從下午五點延後到下午六點。", "项目会"),
        ("今天的項目會調整到下午六點鐘了。", "参加项目会议"),
    ],
)
async def test_mixed_asr_writing_systems_match_and_confirm_without_rewriting_transcript(setup, text, body):
    jobs = []
    service, _, c = await setup(lambda msg: jobs.append(msg) or answer(), content=body)
    ordinary = turn(c, text, 1)
    assert ordinary.user_text == text
    await until(lambda: service.snapshot().adjustment, 0.5)
    assert len(jobs) == 1 and service.snapshot().adjustment.new_trigger_at == NEW - TEN
    confirm = c.prepare(req("確認同步提醒。", "reply"))
    assert confirm.user_text == "確認同步提醒。"
    assert "17点50分" in c.execute(confirm)
    assert (
        service.snapshot().active[0].content == body
        and service.snapshot().active[0].trigger_at == NEW - TEN
    )


@pytest.mark.parametrize(
    "text,body",
    [
        ("今天的項目會改到下午六點，別調整提醒。", "项目会"),
        ("我聽說項目會改到下午六點，還沒確定。", "项目会"),
        ("項目會改到下午六點，別記住。", "项目会"),
        ("今天的项目会改到下午六点了。", "牙科複診後的項目會議"),
        ("項目會改到下午六點，密碼是一二三。", "项目会"),
        ("請翻譯，今天的项目会改到下午六点了。", "项目会"),
    ],
)
async def test_mixed_script_privacy_and_veto_checked_before_flash(setup, text, body):
    jobs = []
    service, _, c = await setup(lambda msg: jobs.append(msg) or answer(), content=body)
    turn(c, text, 1)
    await asyncio.sleep(0.04)
    assert not jobs and not service.snapshot().adjustment
