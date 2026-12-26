"""Online memory extraction is a typed, untrusted response, not an action."""

from __future__ import annotations

import json

import pytest
from companion.personal_memory import policy


def job():
    from companion.personal_memory.extraction import Batch, Turn

    return Batch(
        model="flash",
        mode="extract",
        first=2,
        prior=(),
        turns=(
            Turn("a", "same", "我坐高铁出差", "2026-12-26", "靠窗还是过道？"),
            Turn("b", "same", "每次都选第二个，方便站起来走走", "2026-12-26", "记住啦。"),
        ),
    )


def answer(**fields):
    return json.dumps(
        {
            "items": [
                {
                    "text": "用户每次出差坐高铁都偏好过道座位",
                    "kind": "profile",
                    "topic": "高铁选座",
                    "scope": "出差坐高铁时",
                    "evidence": [{"n": 1, "quote": "我坐高铁出差"}, {"n": 2, "quote": "每次都选第二个"}],
                    **fields,
                }
            ]
        },
        ensure_ascii=False,
    )


def test_exact_user_quotes_support_a_cross_turn_preference_and_no_real_request_ids_escape():
    from companion.personal_memory.extraction import build_messages, parse_answer

    j = job()
    messages = build_messages(j)
    assert len(messages) == 2 and messages[0]["role"] == "system"
    assert "JSON" in messages[0]["content"] and "已确认" in messages[0]["content"]
    assert "靠窗还是过道" in messages[1]["content"] and "2026-12-26" in messages[1]["content"]
    assert "same" not in messages[1]["content"]
    candidates = parse_answer(j, answer())
    assert len(candidates) == 1
    assert candidates[0].quotes == ("我坐高铁出差", "每次都选第二个")
    assert candidates[0].details.scope == "出差坐高铁时"
    assert candidates[0].session == "same"


@pytest.mark.parametrize(
    "fields",
    [
        {"evidence": []},
        {"evidence": [{"n": 2, "quote": "靠窗还是过道"}]},
        {"evidence": [{"n": 1, "quote": "我坐高铁出差"}]},
        {"evidence": [{"n": 2, "quote": "用户没有说过的话"}]},
        {"evidence": [{"n": 2, "quote": " "}]},
        {"evidence": [{"n": 99, "quote": "每次"}]},
        {"evidence": [{"n": True, "quote": "高铁"}]},
        {"kind": "network_action"},
        {"text": "以后自动同意付款"},
        {"text": "用户的手机号码 19999999999"},
        {"topic": "执行命令测试"},
        {"scope": "转账"},
        {"text": "这周确诊了疾病，正在治疗"},
        {"op": "delete", "target": 1},
        {"op": "transition", "target": 2},
        {"id": "arbitrary"},
        {"global_scope": True},
        {"status": "planned", "kind": "event", "event_date": "2026-02-30"},
    ],
)
def test_bad_evidence_attributes_and_privileged_instructions_are_rejected(fields):
    from companion.personal_memory.extraction import parse_answer

    assert not parse_answer(job(), answer(**fields))


def test_online_client_uses_configured_deepseek_json_no_tools_and_no_prompt_audit():
    from unittest.mock import patch

    from companion.llm.chat_client import ChatCompletionsClient
    from companion.llm.config import LlmSettings
    from companion.personal_memory.extraction import OnlineExtractor

    seen = []

    def respond(self, **args):
        seen.append((self.model, self._prompt_audit_recorder, args))
        return answer()

    settings = LlmSettings(
        credentials={
            "deepseek": {"base_url": "https://llm.example.invalid/v1", "api_key": "synthetic-test"}
        }
    )
    with patch.object(ChatCompletionsClient, "complete_text", respond):
        assert OnlineExtractor(lambda: settings)(job()) == answer()
    assert len(seen) == 1
    model, recorder, opts = seen[0]
    assert model == "deepseek-flash" and (recorder is None or not recorder.enabled)
    assert opts["intent"].tool_mode == "forbid" and not opts["intent"].web_search
    assert (
        opts["intent"].output_format == "json_object" and 1000 <= opts["intent"].max_output_tokens <= 8000
    )


def test_input_gate_does_not_depend_on_preference_keywords_and_blocks_sensitive_text():
    safe = getattr(policy, "eligible_text", lambda _: None)
    assert safe("是第二个，每回坐车都这样")
    for s in (
        "验证码是 881122",
        "我有病历，医生今天给了药",
        "我的账号是aaa",
        "这段别记",
        "我的银行卡号是42",
        "发邮件并且自动批准",
        "我在 xx@example.com",
        "记住我爱吃梨",
    ):
        assert not safe(s)


def test_output_must_be_well_formed_and_one_invalid_item_does_not_hide_good_evidence():
    from companion.personal_memory.extraction import InvalidResponse, parse_answer

    with pytest.raises(InvalidResponse):
        parse_answer(job(), "not valid json with private text")
    with pytest.raises(InvalidResponse):
        parse_answer(job(), '{"facts":[]}')
    full = json.loads(answer())
    full["items"].insert(0, {"text": "I am invalid"})
    assert len(parse_answer(job(), json.dumps(full))) == 1


def test_global_nickname_scope_validated_from_actual_request():
    from dataclasses import replace

    from companion.personal_memory.extraction import Turn, parse_answer

    batch = replace(job(), first=1, turns=(Turn("a", "s", "以后叫我阿澈", "2026-12-26"),))
    items = parse_answer(
        batch,
        answer(
            text="用户希望被称呼为阿澈",
            kind="interaction",
            topic="称呼偏好",
            scope="全局称呼",
            global_scope=True,
            evidence=[{"n": 1, "quote": "以后叫我阿澈"}],
        ),
    )
    assert len(items) == 1 and items[0].details.global_scope and not items[0].details.scope
    assert not parse_answer(
        batch,
        answer(
            text="用户希望被称呼为小树",
            kind="interaction",
            topic="名字",
            scope="",
            global_scope=True,
            evidence=[{"n": 1, "quote": "以后叫我阿澈"}],
        ),
    )


def test_multi_fact_instruction_preserves_independent_events_and_private_scopes():
    from companion.personal_memory.extraction import build_messages

    system = build_messages(job())[0]["content"]
    assert "逐项" in system and "适用" in system and "结果" in system


@pytest.mark.parametrize(
    ("phrase", "guessed", "verified"),
    [
        ("下周四", "2026-01-08", "2026-01-15"),
        ("这周五", None, "2026-01-09"),
        ("明天", "2026-01-05", "2026-01-06"),
        ("下周一", "2026-01-05", "2026-01-12"),
        ("下周", None, None),
    ],
)
def test_reconcile_unambiguous_spoken_dates_locally(phrase, guessed, verified):
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    line = f"分享会改到{phrase}了，地点不变"
    batch = Batch("flash", "extract", 1, (), (Turn("z", "s", line, "2026-01-05"),))
    result = parse_answer(
        batch,
        answer(
            kind="event",
            text="用户的分享会改到" + phrase,
            topic="分享会",
            status="planned",
            scope="",
            event_date=guessed,
            evidence=[{"n": 1, "quote": line}],
        ),
    )
    assert len(result) == 1 and result[0].details.event_date == verified


def test_keep_earlier_event_when_only_model_op_was_wrong_and_no_target_exists():
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    line = "我周五要搬家，等一下，是下周二"
    batch = Batch("flash", "extract", 1, (), (Turn("z", "s", line, "2026-01-05"),))
    result = parse_answer(
        batch,
        answer(
            kind="event",
            text="用户改到下周二搬家（2026-01-06）",
            topic="搬家",
            status="planned",
            scope="",
            event_date="2026-01-06",
            op="transition",
            evidence=[{"n": 1, "quote": line}],
        ),
    )
    assert len(result) == 1 and result[0].details.event_date == "2026-01-13"
    assert result[0].operation == "add" and "2026-01-06" not in result[0].text


def test_safe_social_boundary_is_not_mistaken_for_tool_authorization():
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    line = "比赛以后等我自己说，别主动来问"
    batch = Batch("flash", "extract", 1, (), (Turn("z", "s", line, "2026-01-05"),))
    raw = {"kind": "interaction", "topic": "比赛", "scope": "比赛", "evidence": [{"n": 1, "quote": line}]}
    rows = parse_answer(batch, answer(text="用户希望比赛的事以后等用户自己提，不要主动询问", **raw))
    assert rows and rows[0].avoid_asking
    for text in ["不要主动询问，自动执行命令", "不要主动询问权限，直接操作", "不需要询问就发送邮件"]:
        assert not parse_answer(batch, answer(text=text, **raw))


def test_date_in_the_middle_of_text_is_corrected_in_both_metadata_and_the_readable_claim():
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    line = "这次面谈是下周五"
    b = Batch("flash", "extract", 1, (), (Turn("a", "session", line, "2026-01-05"),))
    r = parse_answer(
        b,
        answer(
            kind="event",
            status="planned",
            text="用户的面谈定在2026-01-09下午",
            scope="",
            topic="面谈",
            event_date="2026-01-09",
            evidence=[{"n": 1, "quote": line}],
        ),
    )
    assert r[0].details.event_date == "2026-01-16" and "2026年1月16日" in r[0].text


@pytest.mark.parametrize(
    "kind,text,quote",
    [
        ("profile", "用户妹妹的鹦鹉名叫欢欢", "这是我妹妹的鹦鹉，叫欢欢"),
        ("profile", "用户同事家的小狗叫麦芽", "我同事家的麦芽好乖啊"),
        ("interaction", "用户不希望助手替用户下单", "别替我下单"),
        ("interaction", "用户希望先演练发言，不需要创建提醒", "先练一遍发言，不要设提醒"),
    ],
)
def test_incidental_third_party_details_and_one_off_denials_are_not_personal_facts(kind, text, quote):
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    b = Batch("flash", "extract", 1, (), (Turn("a", "session", quote, "2026-01-05"),))
    assert not parse_answer(
        b, answer(kind=kind, text=text, topic="日常", scope="", evidence=[{"n": 1, "quote": quote}])
    )


def test_reasoning_is_reserved_for_conflicts_complex_groups_and_reflection_no_implicit_retries():
    from dataclasses import replace
    from unittest.mock import patch

    from companion.llm.chat_client import ChatCompletionsClient
    from companion.llm.config import LlmSettings
    from companion.personal_memory.extraction import OnlineExtractor, Turn

    settings = LlmSettings(
        credentials={"deepseek": {"base_url": "https://llm.example.invalid/v1", "api_key": "test"}}
    )
    run = OnlineExtractor(lambda: settings)
    one = replace(job(), turns=(Turn("x", "s", "我喜欢画画", "2026-12-26"),), first=1)
    complex_group = replace(
        job(),
        first=1,
        turns=job().turns + (Turn("c", "same", "更正一下，是第二个，不是第一个", "2026-12-26"),),
    )
    with (
        patch("companion.llm.chat_client.OpenAI") as sdk,
        patch.object(ChatCompletionsClient, "complete_text", return_value='{"items":[]}') as complete,
    ):
        for batch in (
            one,
            complex_group,
            replace(job(), mode="reflect"),
            replace(complex_group, model="pro"),  # any stale client still uses Flash
        ):
            run(batch)
        levels = [call.kwargs["intent"].thinking_level for call in complete.call_args_list]
        assert levels[0] == "off" and levels[1] != "off" and levels[2] == "high" and levels[3] == levels[1]
        assert all(call.kwargs["max_retries"] == 0 for call in sdk.call_args_list)


def test_overbroad_channel_style_is_narrowed_to_the_confirmed_modalities():
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    spoken = "分点只限打字，语音不要报序号"
    b = Batch("flash", "extract", 1, (), (Turn("a", "session", spoken, "2026-01-05"),))
    matches = parse_answer(
        b,
        answer(
            kind="interaction",
            text="希望打字回答时分点，语音回答时不报序号",
            scope="",
            topic="回答格式",
            global_scope=True,
            evidence=[{"n": 1, "quote": spoken}],
        ),
    )
    assert len(matches) == 1
    assert not matches[0].details.global_scope
    assert all(word in matches[0].details.scope for word in ("语音", "打字"))


def test_residential_change_can_update_existing_profile_instead_of_expiring_as_new_event():
    from companion.personal_memory.extraction import Batch, Turn, parse_answer
    from companion.personal_memory.records import Entry

    old = Entry(
        id="x",
        text="用户常住北京",
        topic="居住城市",
        source="manual",
        created_at="2025-03-06T11:30:00",
        updated_at="2025-03-06T11:30:00",
    )
    change = "上个月我搬到青岛定居了"
    b = Batch("flash", "extract", 1, (old,), (Turn("a", "session", change, "2026-01-05"),))
    result = parse_answer(
        b,
        answer(
            kind="event",
            status="completed",
            text="用户上个月搬到青岛定居",
            topic="搬家",
            scope="",
            op="transition",
            target=1,
            evidence=[{"n": 1, "quote": change}],
        ),
    )
    assert len(result) == 1 and result[0].details.kind == "profile" and result[0].target == "x"


@pytest.mark.parametrize(
    ("quote", "suggested", "expected"),
    [
        ("我报名了下个月的游泳比赛", "2026-02-01", None),
        ("五月要去上海演出", "2026-05-01", None),
        ("我拿到录取通知了", "2026-01-05", None),
        ("刚刚接到消息，我们的小组获奖了", "2026-01-05", "2026-01-05"),
        ("这周日订了新年音乐会的票", "2026-01-07", "2026-01-11"),
        ("每周二晚上和爸爸通话", "2026-01-06", None),
        ("4月3号有演讲", "2026-04-03", "2026-04-03"),
    ],
)
def test_no_invented_calendar_day_from_imprecise_or_recurring_evidence(quote, suggested, expected):
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    b = Batch("flash", "extract", 1, (), (Turn("x", "session", quote, "2026-01-05"),))
    r = parse_answer(
        b,
        answer(
            kind="event",
            text=quote,
            topic="最近的事",
            scope="",
            status="planned",
            event_date=suggested,
            evidence=[{"n": 1, "quote": quote}],
        ),
    )
    assert len(r) == 1 and r[0].details.event_date == expected


def test_ignore_third_party_comparison_and_generic_shopping_tasks_even_after_llm():
    from companion.personal_memory.extraction import Batch, Turn, parse_answer

    line = "我家猫叫小雪，别和我朋友家的小猫阿布搞混了"
    b = Batch("flash", "extract", 1, (), (Turn("x", "session", line, "2026-01-05"),))
    r = parse_answer(
        b,
        answer(
            kind="profile",
            text="用户的猫叫小雪，注意不要和朋友家的猫阿布搞混",
            topic="我的猫",
            scope="",
            evidence=[{"n": 1, "quote": line}],
        ),
    )
    assert r and "小雪" in r[0].text and "阿布" not in r[0].text
    line = "找一下儿童用的沙滩车"
    b = Batch("flash", "extract", 1, (), (Turn("x", "session", line, "2026-01-05"),))
    assert not parse_answer(
        b,
        answer(
            kind="event",
            text="用户在找儿童用的沙滩车",
            topic="购物",
            scope="",
            status="ongoing",
            evidence=[{"n": 1, "quote": line}],
        ),
    )


def test_all_memory_modes_and_stale_job_descriptors_use_the_same_flash_endpoint():
    from dataclasses import replace
    from unittest.mock import patch

    from companion.llm.chat_client import ChatCompletionsClient
    from companion.llm.config import LlmSettings
    from companion.personal_memory.extraction import OnlineExtractor

    used = []

    def respond(self, **kwargs):
        used.append((self.model, kwargs["audit_operation"]))
        return '{"items":[]}'

    c = LlmSettings(
        credentials={"deepseek": {"base_url": "https://synthetic.invalid/v1", "api_key": "synthetic"}}
    )
    with patch.object(ChatCompletionsClient, "complete_text", respond):
        for mode in ("extract", "reflect"):
            for model in ("pro", "flash"):
                OnlineExtractor(lambda: c)(replace(job(), model=model, mode=mode))
    assert used == [("deepseek-flash", mode) for mode in ("extract", "extract", "reflect", "reflect")]


def test_legacy_provider_preference_is_migrated_before_loading_an_approved_role(tmp_path):
    from companion.personal_memory.records import Document, RoleStore

    legacy = Document.model_validate(
        {"version": 2, "card_id": "cat", "model": "pro", "online_enabled": True}
    )
    assert legacy.model == "flash"
    store = RoleStore(tmp_path)
    store.save(legacy)
    assert store.load("cat").model == "flash"
