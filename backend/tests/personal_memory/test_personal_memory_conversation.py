"""长期记忆经两条真实通道进入普通对话，敏感命令永不下发到用户配置的模型。"""

from __future__ import annotations

from dataclasses import replace
from queue import Queue
from types import SimpleNamespace

import pytest
from companion.llm.call_trace import ForegroundRequestTrace
from companion.personal_memory.conversation import MemoryConversation
from companion.personal_memory.service import PersonalMemory
from companion.prompt.builder import PromptBuilder, PromptBuildInput
from companion.realtime.assistant_child_runtime import AssistantChildRuntime
from companion.realtime.assistant_process import _process_assistant_control_command
from companion.realtime.assistant_process_bridge import AssistantProcessBridge
from companion.realtime.voice_actions import VoiceActionBroker
from companion.runtime_memory.store import RuntimeMemoryStore

from backend.tests.core.test_foreground_tool_continuation import (
    CHARACTER_CARD,
    RecordingClient,
    _build_agent,
)
from backend.tests.core.test_speech_resume import req

CARD = CHARACTER_CARD.meta.card_id
TEA = "我喜欢喝龙井茶"


def render(prepared):
    return PromptBuilder().build(
        PromptBuildInput(
            current_user_text=prepared.user_text,
            character_card=CHARACTER_CARD,
            foreground_context=prepared.foreground_context,
        )
    )


def test_only_confirmed_records_reach_relevant_foreground_prompts(tmp_path):
    mem = PersonalMemory(tmp_path)
    c = MemoryConversation(mem, lambda: CARD)
    first = c.prepare(req(TEA))
    assert not mem.snapshot(CARD)["suggestions"]
    c.register(first)
    user = req("帮我推荐一种龙井茶", name="B")
    assert TEA not in str(render(c.prepare(user)))
    pending = mem.snapshot(CARD)
    mem.change(CARD, pending["revision"], "confirm", id=pending["suggestions"][0]["id"])
    fresh = PersonalMemory(tmp_path)
    c = MemoryConversation(fresh, lambda: CARD)
    messages = render(c.prepare(user))
    assert TEA in str(messages)
    assert TEA not in str([m for m in messages if m["role"] == "system"])
    assert any("授权" in str(m) and "长期记忆" in str(m) for m in messages)
    assert TEA not in str(render(c.prepare(req("帮我写代码"))))
    assert TEA not in str(render(c.prepare(req("龙井茶", source="system_notice"))))
    fresh.execute(CARD, "忘记" + TEA)
    assert TEA not in str(render(c.prepare(user)))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"source": "system_notice"},
        {"source": "self_reflection_recovery"},
        {"direct_output_text": "ok"},
        {"foreground_context": {"has_base_material_inputs": True}},
        {"foreground_context": {"speech_resume": {"origin": "xyz", "topic": "a"}}},
        {"history_policy": "unattended_episode"},
    ],
)
def test_only_ordinary_single_user_utterances_can_become_suggestions(tmp_path, kwargs):
    mem = PersonalMemory(tmp_path)
    c = MemoryConversation(mem, lambda: CARD)
    c.register(c.prepare(req(TEA, **kwargs)))
    assert not mem.snapshot(CARD)["suggestions"]


def turn(mem, text, *, source="final_asr", decisions=("allow",), active=CARD, identity="A"):
    conversation = MemoryConversation(mem, lambda: active)
    registered = conversation.prepare(req(text, identity, source=source))
    assert registered.foreground_context["personal_memory_command"]
    assert RuntimeMemoryStore().commit_request(registered) is None
    events = []
    checks = []
    answers = iter(decisions)
    public = Queue()
    client = RecordingClient([])
    agent = _build_agent(client)

    def send(cmd, *, runtime_epoch):
        assert runtime_epoch == 3
        _process_assistant_control_command(cmd, child)

    def emit(event):
        events[:] = [replace(event, runtime_epoch=3)]
        checks.append(event)
        bridge.drain_assistant_runtime_once()

    broker = VoiceActionBroker(emit_event=emit, timeout_seconds=1.0)
    agent._voice_action_broker = broker
    child = AssistantChildRuntime(runner=object(), voice_action_broker=broker)
    runtime = SimpleNamespace(
        current_epoch=3, drain_events=lambda: events, submit_control_command_for_epoch=send
    )
    bridge = AssistantProcessBridge(
        assistant_runtime=runtime,
        assistant_request_queue=Queue(),
        assistant_control_queue=Queue(),
        audio_output_scheduler=object(),
        event_queue=public,
        memory_conversation=conversation,
        voice_action_decider=lambda _: (next(answers), 0.05),
    )
    bridge.request_ownership_ledger.claim(registered, bridge_id=bridge.bridge_id)
    output = list(
        agent.stream_user_text(
            registered.user_text,
            now=1.0,
            interaction_session_id="s",
            character_card=CHARACTER_CARD,
            user_call_name="我",
            user_self_intro="",
            user_extra_notes="",
            foreground_context=registered.foreground_context,
            request_trace=ForegroundRequestTrace(identity, "g", source),
        )
    )
    assert not client.calls and public.empty() and checks
    return " ".join(e.payload["text"] for e in output if e.type == "assistant.text_final")


def test_voice_memory_operations_wait_for_correction_and_recheck_the_active_card(tmp_path):
    mem = PersonalMemory(tmp_path)
    assert turn(mem, "记住" + TEA, decisions=("wait", "superseded")) == ""
    assert "没有" in turn(mem, "记住" + TEA, decisions=("stopped",))
    assert not mem.snapshot(CARD)["entries"]
    assert "记住" in turn(mem, "记住" + TEA, decisions=("wait", "allow"))
    assert mem.recall(CARD, "我喜欢什么茶") == [TEA]
    turn(mem, "忘记" + TEA, active="next")
    assert mem.recall(CARD, "我喜欢什么茶") == [TEA]
    turn(mem, "忘记" + TEA)
    assert not mem.snapshot(CARD)["entries"]


@pytest.mark.parametrize("source", ["text_input", "final_asr"])
def test_secret_and_normal_local_commands_are_not_forwarded_to_cloud(tmp_path, source):
    mem = PersonalMemory(tmp_path)
    options = {"source": source, "decisions": () if source == "text_input" else ("allow",)}
    response = turn(mem, "请记住我的密码是topsecret", **options)
    assert "topsecret" not in response and "没有" in response
    assert not mem.snapshot(CARD)["entries"]
    assert "记住" in turn(mem, "请记住" + TEA, **options)
    assert len(mem.snapshot(CARD)["entries"]) == 1
    assert not mem.snapshot(CARD)["suggestions"]


def test_default_asr_diagnostics_do_not_store_unconfirmed_utterances(monkeypatch):
    from companion.realtime import asr_scheduler as asr

    records = []
    monkeypatch.setattr(asr.logger, "info", lambda fmt, *values: records.append(fmt % values))
    scheduler = asr.AsrScheduler(asr_provider=object())
    snapshot = SimpleNamespace(turn_id="t", submitted_at=0.0, byte_count=1000)
    results = iter([("partial", snapshot), ("final", snapshot), None])
    scheduler._take_next_snapshot = lambda: next(results)
    scheduler._run_partial_sync = lambda _: SimpleNamespace(text=TEA)
    scheduler._run_final_sync = lambda _: SimpleNamespace(text=TEA)
    scheduler._run_loop()
    assert scheduler.completed_count == scheduler.completed_final_count == 1
    assert records and TEA not in str(records)


@pytest.mark.parametrize(
    "text", ["记住我的密码是abc?", "请记住这组数字\n验证码是321321", "Remember my password is topsecret?"]
)
def test_credential_commands_stay_local_even_with_question_marks_or_extra_lines(tmp_path, text):
    mem = PersonalMemory(tmp_path)
    reply = turn(mem, text, source="text_input", decisions=())
    assert "没有" in reply
    assert not mem.snapshot(CARD)["entries"]
