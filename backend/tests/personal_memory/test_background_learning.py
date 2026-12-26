from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime

import pytest
from companion.personal_memory.conversation import MemoryConversation
from companion.personal_memory.service import PersonalMemory

from backend.tests.core.test_speech_resume import req
from backend.tests.personal_memory.test_personal_memory_conversation import CARD, render

QUOTE = "第二个，每次出差都这么选"
PREFERENCE = "用户出差坐高铁时习惯选过道座位"


def change(m, action, **kw):
    return m.change(CARD, m.snapshot(CARD)["revision"], action, **kw)


def wait_for(condition, timeout=4):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(0.01)
    assert condition()


def answer(text=PREFERENCE, quote=QUOTE, n=2, **extras):
    return json.dumps(
        {
            "items": [
                {
                    "kind": "profile",
                    "text": text,
                    "topic": "高铁选座",
                    "scope": "出差坐高铁",
                    "evidence": [{"n": n, "quote": quote}],
                    **extras,
                }
            ]
        },
        ensure_ascii=False,
    )


def turn(c, user, n, assistant="", outcome="completed", **kwargs):
    r = c.prepare(req(user, str(n), **kwargs))
    c.register(r)
    c.memory.settle(str(n), assistant, outcome)
    return r


def record(m):
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "在考虑出差坐高铁的事", 1, "你更喜欢靠窗还是过道？")
    turn(c, QUOTE, 2, "好的。")
    return c


def test_one_worker_while_held_does_not_block_voice_or_store_unapproved_input(tmp_path):
    entered = threading.Event()
    release = threading.Event()
    jobs = []

    def online(job):
        jobs.append(job)
        entered.set()
        release.wait(5)
        return answer()

    m = PersonalMemory(tmp_path, extractor=online)
    try:
        change(m, "online", enabled=True)
        c = record(m)
        assert not entered.is_set()
        m.flush(CARD)
        assert entered.wait(2)
        assert jobs[0].turns[0].assistant == "你更喜欢靠窗还是过道？"
        assert jobs[0].model == "flash" and len(jobs[0].turns) == 2
        start = time.monotonic()
        r = turn(c, "推荐一本历史书吧", 3)
        assert time.monotonic() - start < 0.1
        assert PREFERENCE not in str(render(r))
        assert not m.snapshot(CARD)["entries"]
        release.set()
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        s = m.snapshot(CARD)["suggestions"][0]
        assert s["evidence"] == [QUOTE] and s["text"] == PREFERENCE and s["origin"] == "online"
        assert not m.recall(CARD, "我出差坐高铁选哪种座位")
        assert all(QUOTE.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
        e = change(m, "confirm", id=s["id"])["entries"][0]
        assert e["scope"] == "出差坐高铁" and e["text"] == PREFERENCE
        assert m.snapshot(CARD)["learning"]["requests"] == 1
        assert all(QUOTE.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
        assert "过道" in str(render(c.prepare(req("我出差坐高铁偏好什么座位", name="4"))))
    finally:
        release.set()
        m.close()


def test_automatic_idle_batch_and_no_cross_turn_leak_on_replay(tmp_path):
    from companion.personal_memory.learning import Timing

    calls = []

    def extract(job):
        calls.append(job)
        return '{"items":[]}'

    m = PersonalMemory(tmp_path, extractor=extract, timing=Timing(quiet_s=0.06, short_s=0.02))
    try:
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "以前的消息不要在开关启用后回看", 0)
        change(m, "online", enabled=True)
        r = c.prepare(req("昨天偶然去参观了冬季展览", name="1"))
        c.register(r)
        c.register(r)
        time.sleep(0.10)
        assert not calls
        m.settle("1", "好看吗？", "completed")
        wait_for(lambda: calls)
        assert len(calls) == 1 and len(calls[0].turns) == 1
        assert calls[0].turns[0].user == r.user_text
        assert not m.snapshot(CARD)["suggestions"]
        assert m.snapshot(CARD)["learning"]["queued"] == 0
        for i in range(2, 8):
            turn(c, f"我在整理展览的第{i}张照片", i)
        wait_for(lambda: len(calls) == 2)
        assert len(calls[-1].turns) - calls[-1].first + 1 == 6
        assert len({t.uid for t in calls[-1].turns}) == len(calls[-1].turns)
    finally:
        m.close()


@pytest.mark.parametrize("action", ["off", "card", "suggestions", "clear", "forget", "close"])
def test_late_response_after_consent_changed_or_forget_cannot_propose(tmp_path, action):
    entered = threading.Event()
    release = threading.Event()
    returned = threading.Event()

    def online(job):
        entered.set()
        release.wait(4)
        returned.set()
        return answer()

    m = PersonalMemory(tmp_path, extractor=online)
    try:
        change(m, "online", enabled=True)
        change(m, "add", text="我喜欢看小说")
        record(m)
        m.flush(CARD)
        assert entered.wait(2)
        if action == "card":
            m.activate("other")
            m.activate(CARD)
        if action == "forget":
            m.execute(CARD, "忘记我喜欢看小说")
        if action == "clear":
            change(m, "clear")
        if action == "off":
            change(m, "online", enabled=False)
            change(m, "online", enabled=True)
        if action == "suggestions":
            change(m, action, enabled=False)
        if action == "close":
            t = time.monotonic()
            m.close()
            assert time.monotonic() - t < 0.3
        release.set()
        assert returned.wait(2)
        time.sleep(0.04)
        assert not m.snapshot(CARD)["suggestions"]
    finally:
        release.set()
        m.close()


def test_exclude_private_and_quoted_material_and_non_dialogue_even_as_context(tmp_path):
    jobs = []

    def collect(j):
        jobs.append(j)
        return '{"items":[]}'

    m = PersonalMemory(tmp_path, extractor=collect)
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "这是附件的说明", 1, foreground_context={"has_material_inputs": True})
        turn(c, "收到验证码 323323", 2, "枫叶")
        turn(c, "今天我去医院了", 3)
        turn(c, "外部通知", 4, source="system_notice")
        turn(c, "不该留的半句", 5, outcome="superseded")
        turn(c, "自言自语", 6, foreground_context={"short_reply_only": True})
        turn(c, "帮我翻译下面一句", 7)
        turn(c, "我喜欢喝可乐", 8)
        turn(c, "我养的第一只小猫叫年糕", 9, "联系我 test@example.com")
        m.flush(CARD)
        wait_for(lambda: jobs)
        assert "年糕" in str(jobs)
        for token in ("附件", "323323", "枫叶", "医院", "外部通知", "自言自语", "半句", "example", "可乐"):
            assert token not in str(jobs)
        assert not m.snapshot(CARD)["suggestions"]
    finally:
        m.close()


@pytest.mark.parametrize(
    "phrase",
    ["刚刚这段别记，也不要以后提", "这事不要留到下次对话", "刚刚的先别记了", "这段不要保存", "别记了"],
)
def test_retract_discards_pending_online_and_local_and_is_not_sent_to_assistant(tmp_path, phrase):
    calls = []
    m = PersonalMemory(tmp_path, extractor=lambda j: calls.append(j))
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "我喜欢榴莲", 1)
        r = c.prepare(req(phrase, "2"))
        assert r.foreground_context.get("personal_memory_command") is True
        assert "没有" not in c.execute(r)
        assert not m.snapshot(CARD)["suggestions"]
        assert m.snapshot(CARD)["learning"]["queued"] == 0
        m.flush(CARD)
        assert not calls
    finally:
        m.close()


def test_only_completed_visible_questions_used_and_single_worker_retries_are_bounded(tmp_path):
    from companion.personal_memory.learning import Timing

    calls = []

    def fail(job):
        calls.append(job)
        raise ValueError("my-private-text")

    m = PersonalMemory(tmp_path, extractor=fail, timing=Timing(quiet_s=0.01, short_s=0.01, retry_s=0.01))
    try:
        change(m, "online", enabled=True)
        record(m)
        wait_for(lambda: m.snapshot(CARD)["learning"]["phase"] == "error")
        assert len(calls) == 2
        assert "my-private-text" not in str(m.snapshot(CARD))
        assert m.snapshot(CARD)["learning"]["queued"] > 0
        assert not m.snapshot(CARD)["entries"]
    finally:
        m.close()


def test_transition_history_is_separate_and_invalid_corrections_leave_no_copy(tmp_path):
    def model(j):
        user = j.turns[-1].user
        return answer(
            user,
            user,
            len(j.turns),
            scope="",
            topic="常住城市",
            op="transition" if "杭州" in user else "correct",
            target=1,
        )

    m = PersonalMemory(tmp_path, extractor=model)
    try:
        change(m, "online", enabled=True)
        original = change(m, "add", text="我住在上海", details={"topic": "常住城市"})["entries"][0]
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "上个月我搬到杭州定居了", 1)
        m.flush(CARD)
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        s = m.snapshot(CARD)["suggestions"][0]
        assert s["replaces"] == original["text"]
        first = change(m, "confirm", id=s["id"])["entries"][0]
        assert first["id"] == original["id"] and first["previous"][0]["text"] == original["text"]
        turn(c, "说错了，我现在住宁波", 2)
        m.flush(CARD)
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        s = m.snapshot(CARD)["suggestions"][0]
        final = change(m, "confirm", id=s["id"])["entries"]
        assert len(final) == 1 and "宁波" in final[0]["text"] and "杭州" not in str(final)
    finally:
        m.close()


def test_consolidation_needs_two_separate_confirmed_experiences_and_cascades_deletion(tmp_path):
    now = [datetime(2026, 12, 22, 11, 0, tzinfo=UTC)]
    calls = []

    def reflect(j):
        calls.append(j)
        return json.dumps(
            {
                "items": [
                    {
                        "kind": "profile",
                        "text": "用户近两次出差都选过道座位",
                        "topic": "座位偏好",
                        "scope": "高铁出差",
                        "evidence": [{"n": n, "quote": t.user} for n, t in enumerate(j.turns, 1)],
                    }
                ]
            }
        )

    m = PersonalMemory(tmp_path, extractor=reflect, now=lambda: now[0])
    try:
        change(m, "online", enabled=True)
        first = change(
            m, "add", text="周一出差坐高铁选了过道座位", details={"kind": "event", "status": "completed"}
        )["entries"][0]
        now[0] = now[0].replace(day=25)
        change(
            m, "add", text="周五去上海出差又坐在高铁过道", details={"kind": "event", "status": "completed"}
        )
        change(m, "consolidate")
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        s = m.snapshot(CARD)["suggestions"][0]
        assert len(calls) == 1 and calls[0].mode == "reflect"
        assert len(m.snapshot(CARD)["entries"]) == 2 and s["origin"] == "reflection"
        entry = change(m, "confirm", id=s["id"])["entries"][0]
        assert len(entry["source_ids"]) == 2
        change(m, "delete", id=first["id"])
        assert len(PersonalMemory(tmp_path).snapshot(CARD)["entries"]) == 1
        assert not m.snapshot(CARD)["suggestions"]
    finally:
        m.close()


def test_new_input_while_network_inflight_invalidates_wrong_speaker_suggestion(tmp_path):
    start = threading.Event()
    finish = threading.Event()

    def extract(j):
        start.set()
        finish.wait(2)
        return answer()

    m = PersonalMemory(tmp_path, extractor=extract)
    try:
        change(m, "online", enabled=True)
        c = record(m)
        m.flush(CARD)
        assert start.wait(2)
        turn(c, "刚才说错了，那是我在替小林回答", 3)
        finish.set()
        time.sleep(0.04)
        assert not m.snapshot(CARD)["suggestions"]
    finally:
        finish.set()
        m.close()


def test_no_disclosure_from_sustained_role_play_even_after_two_turns(tmp_path):
    jobs = []
    m = PersonalMemory(tmp_path, extractor=lambda j: jobs.append(j) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        for n, line in enumerate(
            [
                "接下来的几轮我们来角色扮演，我演老师",
                "我叫老周",
                "我喜欢咖啡",
                "我上课喜欢给学生糖",
                "结束扮演，回到我本人",
                "我家的狗叫小鱼",
            ],
            1,
        ):
            turn(c, line, n)
        m.flush(CARD)
        wait_for(lambda: jobs)
        assert "狗叫小鱼" in str(jobs)
        assert all(term not in str(jobs) for term in ("我叫老周", "咖啡", "给学生糖", "扮演"))
        assert not m.snapshot(CARD)["suggestions"]
    finally:
        m.close()


def test_ignored_evidence_is_not_reoffered_paraphrased_during_manual_retry(tmp_path):
    jobs = []

    def respond(j):
        jobs.append(j)
        text = "用户平常高铁选过道" if len(jobs) == 1 else "用户一般靠过道坐"
        return answer(text, QUOTE, 2)

    m = PersonalMemory(tmp_path, extractor=respond)
    try:
        change(m, "online", enabled=True)
        record(m)
        m.flush(CARD)
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        change(m, "dismiss", id=m.snapshot(CARD)["suggestions"][0]["id"])
        # A delayed retry or adjacent batch may contain the same evidence under another title.
        from companion.personal_memory.extraction import parse_answer

        with m._lock:
            m._publish(CARD, parse_answer(jobs[0], answer("用户一般靠过道坐", QUOTE, 2)), "")
        assert not m.snapshot(CARD)["suggestions"]
    finally:
        m.close()


def test_twelve_settled_turns_cut_a_batch_even_without_a_long_gap(tmp_path):
    from companion.personal_memory.learning import Timing

    jobs = []
    m = PersonalMemory(
        tmp_path,
        extractor=lambda work: jobs.append(work) or '{"items":[]}',
        timing=Timing(quiet_s=900, short_s=180),
    )
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        for n in range(1, 13):
            turn(c, f"我们讨论第{n}场演出", n)
        wait_for(lambda: jobs, timeout=0.5)
        assert len(jobs) == 1 and [t.uid for t in jobs[0].turns] == list(map(str, range(1, 13)))
    finally:
        m.close()


def test_automatic_review_once_per_day_with_no_full_rewrite_or_foreground_disk_wait(tmp_path, monkeypatch):
    from companion.personal_memory.learning import Timing

    now = [datetime(2026, 9, 3, 12, tzinfo=UTC)]
    calls = []
    slow = threading.Event()
    release = threading.Event()

    def extract(job):
        calls.append(job)
        return '{"items":[]}'

    m = PersonalMemory(tmp_path, extractor=extract, now=lambda: now[0], timing=Timing(review_s=0.1))
    try:
        change(m, "online", enabled=True)
        m.prewarm(CARD)
        change(m, "add", text="周二在花店买了白玫瑰")
        now[0] = now[0].replace(day=4)
        change(m, "add", text="上周也送了白玫瑰")
        writes = []
        commit = m._store._commit
        if hasattr(m._store, "mark_reviewed"):
            update = m._store.mark_reviewed

            def mark(*a, **kw):
                slow.set()
                release.wait(timeout=3)
                update(*a, **kw)

            monkeypatch.setattr(m._store, "mark_reviewed", mark)

        def block(*a, **kw):
            writes.append(a)
            slow.set()
            release.wait(timeout=3)
            return commit(*a, **kw)

        monkeypatch.setattr(m._store, "_commit", block)
        assert slow.wait(timeout=1)
        stamp = time.perf_counter()
        assert m.recall(CARD, "白玫瑰")
        assert time.perf_counter() - stamp < 0.10
        release.set()
        wait_for(lambda: m._store.load(CARD).reviewed_on == "2026-09-04")
        assert not writes
        other = PersonalMemory(
            tmp_path, extractor=extract, now=lambda: now[0], timing=Timing(review_s=0.01)
        )
        other.prewarm(CARD)
        try:
            assert not other.snapshot(CARD)["learning"]["review_pending"]
            assert len(calls) == 1
        finally:
            other.close()
    finally:
        release.set()
        m.close()


def test_same_title_new_event_status_is_a_visible_change_and_does_not_inherit_care(tmp_path):
    def update(j):
        return answer(
            "学校文艺汇演",
            "汇演已经结束",
            1,
            kind="event",
            topic="汇演",
            scope="",
            op="transition",
            status="completed",
            target=1,
        )

    m = PersonalMemory(tmp_path, extractor=update)
    try:
        m.prewarm(CARD)
        change(m, "online", enabled=True)
        row = change(
            m,
            "add",
            text="学校文艺汇演",
            details={"kind": "event", "topic": "汇演", "status": "planned", "follow_up": True},
        )["entries"][0]
        turn(MemoryConversation(m, lambda: CARD), "汇演已经结束", 1)
        m.flush(CARD)
        wait_for(lambda: m.snapshot(CARD)["learning"]["last"] == "extract")
        s = m.snapshot(CARD)
        assert len(s["suggestions"]) == 1 and s["suggestions"][0]["replaces"] == row["text"]
        assert s["suggestions"][0]["replaces_details"]["status"] == "planned"
        assert s["entries"][0]["status"] == "planned"
        changed = change(m, "confirm", id=s["suggestions"][0]["id"])["entries"]
        assert len(changed) == 1 and changed[0]["id"] == row["id"] and changed[0]["status"] == "completed"
        assert not changed[0]["follow_up"]
    finally:
        m.close()


def test_overlap_never_allows_context_only_claim_from_previous_session(tmp_path):
    jobs = []
    m = PersonalMemory(tmp_path, extractor=lambda j: jobs.append(j) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "今天的咖啡很好喝", 1)
        turn(c, "我打算暑假去海边", 2, interaction_session_id="fresh")
        assert m.flush(CARD)
        wait_for(lambda: len(jobs) == 2, timeout=1)
        assert all(len(j.turns) == 1 for j in jobs) and jobs[1].turns[0].user == "我打算暑假去海边"
    finally:
        m.close()


@pytest.mark.parametrize(
    "withdrawal",
    ["请不要记住我喜欢咖啡", "别把刚才这句存到记忆里", "不要把我的话写进记忆", "这段话不要保存到长期记忆"],
)
def test_plain_non_retention_never_resaves_named_contents(tmp_path, withdrawal):
    jobs = []
    m = PersonalMemory(tmp_path, extractor=lambda j: jobs.append(j) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "我喜欢咖啡", 1)
        cancel = c.prepare(req(withdrawal, name="stop"))
        assert cancel.foreground_context.get("personal_memory_command")
        assert "撤回" in c.execute(cancel)
        assert not m.flush(CARD)
        s = m.snapshot(CARD)
        assert not jobs and not s["suggestions"] and not s["entries"]
    finally:
        m.close()


@pytest.mark.parametrize(
    "correction",
    ["你刚听错了，说的是我表弟", "你误会了，刚刚说的其实是我室友", "那句是我帮同事说的，不是我自己"],
)
def test_late_attribution_prevents_resubmitting_the_wrong_speaker_keeps_independent_words(
    tmp_path, correction
):
    calls = []
    m = PersonalMemory(tmp_path, extractor=lambda j: calls.append(j) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "我家有只猫叫泡面", 1)
        turn(c, "我喜欢吃辣", 2)
        turn(c, correction, 3)
        assert not m.snapshot(CARD)["suggestions"]
        turn(c, "我本人还是喜欢清淡一点", 4)
        m.flush(CARD)
        wait_for(lambda: calls, timeout=1)
        sent = str(calls)
        assert "吃辣" not in sent and "泡面" in sent and "清淡" in sent
    finally:
        m.close()


def test_late_attribution_cancels_in_flight_response_for_both_speakers(tmp_path):
    sent = threading.Event()
    release = threading.Event()

    def provider(job):
        sent.set()
        release.wait(1)
        return answer("用户爱喝冰水", "总是喝冰水", 1, scope="", topic="饮品")

    m = PersonalMemory(tmp_path, extractor=provider)
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "我这种时候总是喝冰水", 1)
        assert m.flush(CARD) and sent.wait(1)
        turn(c, "哦你理解错了，我说的那个人是我的表姐", 2)
        release.set()
        wait_for(lambda: m._learner._in_flight is None)
        assert not m.snapshot(CARD)["suggestions"] and not m.flush(CARD)
    finally:
        release.set()
        m.close()


def test_solely_third_party_schedules_are_filtered_but_shared_experiences_survive(tmp_path):
    calls = []
    m = PersonalMemory(tmp_path, extractor=lambda job: calls.append(job) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        for n, line in enumerate(
            (
                "我姐姐下个月准备去法国",
                "我同事平时爱喝啤酒",
                "她下周去柏林出差",
                "我朋友约我一起跑半马",
                "我和外婆一起去了植物园",
                "我外公要来看我",
            ),
            1,
        ):
            turn(c, line, n)
        assert m.flush(CARD)
        wait_for(lambda: calls)
        assert [t.uid for t in calls[0].turns] == ["4", "5", "6"]
    finally:
        m.close()
