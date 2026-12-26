"""Temporal state, topical scope and the cost of a single user admission."""

from datetime import UTC, datetime, timedelta, timezone

from companion.personal_memory.conversation import MemoryConversation
from companion.personal_memory.service import PersonalMemory

from backend.tests.core.test_speech_resume import req
from backend.tests.personal_memory.test_background_learning import CARD, change, turn
from backend.tests.personal_memory.test_personal_memory_conversation import render


def memories(prepared):
    return prepared.foreground_context.get("personal_memories", [])


def test_inherit_an_elliptical_question_but_not_the_wrong_beneficiary_or_trivia(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我不吃香菜")
    c = MemoryConversation(m, lambda: CARD)
    assert memories(turn(c, "晚饭吃什么？", 1))
    assert memories(turn(c, "那换一个呢？", 2)) == ["我不吃香菜"]
    assert not memories(turn(c, "香菜原产于哪里？", 3))
    turn(c, "帮我选晚饭", 4)
    assert not memories(turn(c, "给同事点一份晚饭，他喜欢香菜", 5))
    assert not memories(turn(c, "那换一个呢", 6, interaction_session_id="other"))


def test_names_and_communication_preferences_have_scope_across_channels(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我参加读书会时只用英文名 Nora", details={"topic": "读书会", "scope": "读书会"})
    change(m, "add", text="我希望你回答时慢一点", details={"kind": "interaction", "scope": "语音聊天"})
    c = MemoryConversation(m, lambda: CARD)
    assert not memories(c.prepare(req("现在几点", name="1", source="text_input")))
    assert any("慢一点" in t for t in memories(c.prepare(req("现在几点", name="2"))))
    assert not any("Nora" in t for t in memories(c.prepare(req("现在几点", name="3"))))
    assert "Nora" in str(memories(c.prepare(req("在读书会你怎么称呼我", name="4"))))
    change(
        m,
        "add",
        text="用户压力大时希望先被倾听，等用户开口再给建议",
        details={"scope": "压力大时", "kind": "interaction", "topic": "倾听"},
    )
    assert "先被倾听" in str(memories(c.prepare(req("我工作压力实在有点大", name="5"))))
    assert "先被倾听" not in str(memories(c.prepare(req("物理学上压力怎么计算", name="6"))))


def test_event_recency_expiry_completed_and_long_lived_moments(tmp_path):
    today = [datetime(2026, 12, 26, 14, tzinfo=timezone(timedelta(hours=8)))]
    m = PersonalMemory(tmp_path, now=lambda: today[0])
    change(
        m,
        "add",
        text="下周一约了项目答辩",
        details={"topic": "星桥答辩", "kind": "event", "status": "planned", "event_date": "2026-12-28"},
    )
    change(
        m,
        "add",
        text="第一本小鲸鱼绘本被录用，和助手一起改的下雨那页保留了",
        details={
            "topic": "我的绘本",
            "kind": "event",
            "status": "completed",
            "important": True,
            "event_date": "2026-12-23",
        },
    )
    assert "答辩" in str(m.recall(CARD, "我最近有什么安排？"))
    assert "2026-12-28" in str(m.recall(CARD, "我下周一要做什么？"))
    assert "2026-12-28" in str(m.recall(CARD, "我的星桥答辩是什么时候"))
    today[0] += timedelta(days=4)
    assert "结果未知" in str(m.recall(CARD, "我的项目答辩怎么样了"))
    today[0] += timedelta(days=200)
    assert "答辩" not in str(m.recall(CARD, "最近有什么事"))
    assert "小鲸鱼" not in str(m.recall(CARD, "我最近有什么安排"))
    assert "小鲸鱼" in str(m.recall(CARD, "第二本绘本又卡住了"))
    assert "小鲸鱼" in str(m.recall(CARD, "有哪次共同经历对我意义很大"))
    assert "答辩" in str(m.recall(CARD, "还记得我那场答辩吗"))
    assert not m.recall(CARD, "明天早餐吃点啥")
    assert len(m.snapshot(CARD)["entries"]) == 2


def test_unconfirmed_change_pauses_stale_value_without_persisting_it(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我喜欢香菜")
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "我不喜欢香菜", 1)
    assert not memories(c.prepare(req("今晚吃什么", name="2")))
    assert m.snapshot(CARD)["entries"][0]["text"] == "我喜欢香菜"
    change(m, "dismiss", id=m.snapshot(CARD)["suggestions"][0]["id"])
    assert memories(c.prepare(req("晚饭吃什么", name="3"))) == ["我喜欢香菜"]


def test_explicit_look_back_exposes_prior_state_only_if_requested(tmp_path):
    from backend.tests.personal_memory.test_background_learning import answer, wait_for

    def extract(j):
        s = j.turns[-1].user
        return answer(s, s, len(j.turns), topic="常住城市", scope="", target=1, op="transition")

    m = PersonalMemory(tmp_path, extractor=extract)
    try:
        change(m, "online", enabled=True)
        change(m, "add", text="我住在上海", details={"topic": "常住城市"})
        c = MemoryConversation(m, lambda: CARD)
        turn(c, "上个月我搬到杭州定居了", 1)
        m.flush(CARD)
        wait_for(lambda: m.snapshot(CARD)["suggestions"])
        change(m, "confirm", id=m.snapshot(CARD)["suggestions"][0]["id"])
        assert "上海" in str(m.recall(CARD, "我以前住在哪个城市？"))
        assert "杭州" in str(m.recall(CARD, "现在我住在哪个城市？"))
        assert "上海" not in str(m.recall(CARD, "现在我住在哪个城市？"))
        assert "上海" not in str(render(c.prepare(req("我现在住哪里"))))
    finally:
        m.close()


def test_pins_never_override_relevance_and_prompt_caps_are_preserved(tmp_path):
    m = PersonalMemory(tmp_path)
    first = change(m, "add", text="我喜欢公路自行车", details={"topic": "公路骑行"})["entries"][0]
    for i in range(5):
        change(m, "add", text=f"我喜欢看第{i}场自行车赛", details={"topic": "自行车"})
    change(m, "pin", id=first["id"], enabled=True)
    rows = m.recall(CARD, "给我推荐一款自行车")
    assert "公路自行车" in rows[0] and len(rows) <= 3
    assert not m.recall(CARD, "长江有多长？")
    change(m, "recall", enabled=False)
    assert m.recall(CARD, "我喜欢什么自行车？") == []


def test_recent_active_fact_cannot_become_global_through_auto_extraction(tmp_path):
    m = PersonalMemory(tmp_path)
    change(
        m,
        "add",
        text="用户希望工作日会议时用英文回答",
        details={"kind": "interaction", "scope": "工作日会议"},
    )
    assert m.recall(CARD, "我想吃什么午饭") == []
    assert m.recall(CARD, "工作日上午的会议，怎么说好？")


def test_closed_history_and_scoped_style_limits_reach_the_foreground_model(tmp_path):
    m = PersonalMemory(tmp_path)
    change(
        m,
        "add",
        text="用户的民乐考级原定3月8日",
        details={"topic": "民乐考级", "kind": "event", "status": "unknown"},
    )
    c = MemoryConversation(m, lambda: CARD)
    rules = " ".join(
        str(row) for row in render(c.prepare(req("我的民乐考级有消息吗"))) if row["role"] == "system"
    )
    assert all(w in rules for w in ("结果", "适用", "追问"))


def test_interrupt_does_not_leave_latent_suppression_after_pending_entry_vanishes(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我爱吃花生")
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "我不爱吃花生", 1, outcome="cancelled")
    assert m.recall(CARD, "晚饭吃什么") == ["我爱吃花生"]
    turn(c, "我不爱吃花生", 2)
    assert not m.recall(CARD, "晚饭吃什么")
    assert "撤回" in m.execute(CARD, "刚才那段别记")
    assert m.recall(CARD, "晚饭吃什么") == ["我爱吃花生"]


def test_do_not_use_a_narrow_alias_or_shift_preference_to_a_new_scope(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我只在学校乐团让大家叫我小鱼", details={"scope": "学校乐团"})
    change(m, "add", text="我出差坐高铁喜欢过道", details={"scope": "出差坐高铁"})
    assert not m.recall(CARD, "你平时该叫我什么？")
    assert "小鱼" in str(m.recall(CARD, "在学校乐团里我叫什么？"))
    assert "过道" in str(m.recall(CARD, "出差时高铁怎么选座"))
    assert not m.recall(CARD, "给我讲讲坐飞机选过道还是靠窗")


def test_follow_up_reference_with_implicit_personal_subject_without_trailing_particles(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我家鹦鹉受惊会钻进帘子里", details={"topic": "鹦鹉"})
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "说起我家的鹦鹉", 1)
    assert "帘子" in str(memories(turn(c, "它平常害怕都往哪跑？", 2)))
    assert "帘子" in str(memories(turn(c, "你印象里它害怕时在哪？", 3)))
    assert "帘子" not in str(memories(turn(c, "一般鹦鹉需要哪些营养？", 4)))


def test_other_person_and_plain_information_block_a_vague_self_reference(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我偏好抹茶口味的早餐", details={"topic": "早餐"})
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "明早一起选早餐", 1)
    for i, q in enumerate(
        (
            "帮我给隔壁新来的朋友推荐早餐",
            "给完全没下过厨的人写份早餐指南",
            "早餐的起源是什么",
            "那早餐一般都有什么营养成分？",
        ),
        2,
    ):
        assert not memories(turn(c, q, i))
    assert memories(turn(c, "早饭给我做什么好", 7))


def test_new_concrete_subject_does_not_inherit_previous_constraint(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我不爱喝加糖拿铁")
    change(m, "add", text="我喜欢打羽毛球")
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "早上来杯咖啡", 1)
    assert "拿铁" not in str(memories(turn(c, "那打羽毛球呢", 2)))
    assert "羽毛球" in str(memories(turn(c, "以后打羽毛球用什么拍子？", 3)))


def test_short_standalone_facts_never_inherit_a_different_subject(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我喜欢喝红茶")
    c = MemoryConversation(m, lambda: CARD)
    for i, fact in enumerate(("茶树能长多高？", "机场时速限制是多少？", "旧书怎么回收？")):
        turn(c, "来杯红茶", i * 2)
        assert not memories(turn(c, fact, i * 2 + 1))


def test_explicit_local_memory_understands_a_dated_plan_even_without_a_model(tmp_path):
    m = PersonalMemory(tmp_path, now=lambda: datetime(2026, 12, 26, 14, tzinfo=UTC))
    assert "记住了" in m.execute(CARD, "请记住我下周一要去设计学院面试")
    stored = m.snapshot(CARD)["entries"][0]
    assert stored["kind"] == "event" and stored["status"] == "planned"
    assert stored["event_date"] == "2026-12-28" and not stored["follow_up"]
    assert "设计学院" in str(m.recall(CARD, "我下周一有什么事？"))
    assert "记住了" in m.execute(CARD, "记住我每周二都上钢琴课")
    assert m.snapshot(CARD)["entries"][0]["event_date"] is None


def test_per_message_permission_for_style_is_explicit_even_for_unconditional_language(tmp_path):
    m = PersonalMemory(tmp_path)
    row = change(m, "add", text="以后叫我蓝星", details={"kind": "interaction", "global_scope": True})[
        "entries"
    ][0]
    assert m.recall(CARD, "现在几点")
    change(
        m, "edit", id=row["id"], text=row["text"], details={"kind": "interaction", "global_scope": False}
    )
    assert not m.recall(CARD, "现在几点")
    assert m.recall(CARD, "我希望你叫我什么？")


def test_unknown_days_and_narrow_voice_boundaries_do_not_turn_into_opening_lines(tmp_path):
    m = PersonalMemory(tmp_path)
    change(
        m,
        "add",
        text="谈起比赛时语音回答不要报分数",
        details={"kind": "interaction", "scope": "谈比赛时的语音交流"},
    )
    assert not m.recall(CARD, "我随便听点歌", source="final_asr")
    assert "分数" in str(m.recall(CARD, "我这次比赛还行吗", source="final_asr"))
    assert not m.recall(CARD, "我的比赛怎么样", source="text_input")


def test_wrong_role_topic_cannot_be_reused_after_switch_back(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我不吃猪肉")
    c = MemoryConversation(m, lambda: CARD)
    assert memories(turn(c, "今晚吃什么", 1))
    m.activate("guest")
    m.activate(CARD)
    assert not memories(turn(c, "再来一个呢", 2))


def test_knowledge_templates_are_not_personal_topics_but_personal_advice_still_is(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我选咖啡机主要看能不能手动控温", details={"topic": "咖啡机"})
    for text in (
        "咖啡机是怎么调节温度的？",
        "商用咖啡机由哪些部件组成？",
        "介绍一下咖啡机的通用操作步骤。",
        "咖啡机行业如何制定维修标准？",
        "帮我表妹挑台咖啡机，她要便携的",
        "咖啡机出厂检测的流程是怎样的？",
    ):
        assert not m.recall(CARD, text), text
    for text in ("给我推荐一台咖啡机", "我喜欢哪种咖啡机？", "按我的要求怎么选咖啡机？"):
        assert m.recall(CARD, text), text


def test_unstated_reference_can_be_recalled_in_a_choice_request(tmp_path):
    m = PersonalMemory(tmp_path)
    change(m, "add", text="我用树脂做首饰总选透明底色", details={"topic": "树脂首饰"})
    c = MemoryConversation(m, lambda: CARD)
    turn(c, "这周又要做树脂首饰", 1)
    assert "透明" in str(memories(turn(c, "底色挑哪一种合适？", 2)))
    assert not memories(turn(c, "树脂制品是怎么固化的？", 3))


def test_mac_voice_vector_wait_is_hard_bounded_and_does_not_cut_text_budget(tmp_path, monkeypatch):
    from concurrent.futures import Future

    from companion.personal_memory import semantic

    from backend.tests.personal_memory.test_semantic_recall import (
        ASK,
        BOOK,
        FakeEncoder,
        until,
    )

    enc = FakeEncoder()
    monkeypatch.setattr(semantic, "native_backend", lambda: "mlx")
    monkeypatch.setattr(semantic, "load_encoder", lambda *a, **kw: enc)
    m = PersonalMemory(tmp_path)
    try:
        change(m, "add", text=BOOK)
        change(m, "semantic", enabled=True)
        until(lambda: m.recall(CARD, ASK) == [BOOK])
        requested = []
        original = Future.result

        def timed(self, timeout=None):
            requested.append(timeout)
            return original(self, timeout)

        monkeypatch.setattr(Future, "result", timed)
        assert m.recall(CARD, ASK, source="final_asr") == [BOOK]
        assert requested[-1] <= 0.008
        assert m.recall(CARD, ASK, source="text_input") == [BOOK]
        assert requested[-1] > 0.008
    finally:
        m.close()


def test_enabling_layered_memory_switches_prompt_limit_immediately_without_restart(tmp_path):
    m = PersonalMemory(tmp_path)
    try:
        for i in range(7):
            change(m, "add", text=f"我习惯杯子用第{i}号")
        change(m, "online", enabled=True)
        actual = m.recall(CARD, "我喜欢什么杯子")
        assert len(actual) == 3
    finally:
        m.close()
    reopened = PersonalMemory(tmp_path)
    try:
        assert reopened.recall(CARD, "我喜欢什么杯子") == actual
    finally:
        reopened.close()
