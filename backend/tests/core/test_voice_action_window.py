"""语音改口期间，验证写操作进入工具编排器之前的决策。"""

from __future__ import annotations

from threading import Event
from types import SimpleNamespace

import pytest
from companion.llm.call_trace import ForegroundRequestTrace
from companion.realtime.interaction_state import InteractionState

from backend.tests.core.test_foreground_tool_continuation import (
    CHARACTER_CARD,
    RecordingClient,
    _build_agent,
    _execution_context,
    _tool_call,
)


def request(state, name, at):
    state.on_user_speech_started(at - 0.5)
    state.complete_final_asr_handoff(at, assistant_request_id=name)


def test_wait_for_the_speaker_and_only_release_the_latest_request_once():
    state = InteractionState()
    request(state, "six", 1.0)
    assert state.voice_action_decision("six", now=1.1)[0] == "wait"
    state.on_user_speech_started(1.6)
    assert state.voice_action_decision("six", now=2.6)[0] == "wait"
    state.complete_final_asr_handoff(2.7, assistant_request_id="seven")
    assert state.voice_action_decision("six", now=3.0)[0] == "superseded"
    assert state.voice_action_decision("seven", now=3.0)[0] == "wait"
    assert state.voice_action_decision("seven", now=4.0)[0] == "allow"
    assert state.voice_action_decision("seven", now=4.1)[0] != "allow"


def test_tentative_voice_start_holds_a_write_but_does_not_kill_it_on_noise():
    state = InteractionState()
    request(state, "first", 0.0)
    state.note_voice_onset(now=0.79)
    assert state.voice_action_decision("first", now=0.9)[0] == "wait"
    assert state.voice_action_decision("first", now=1.4)[0] == "allow"


def test_backchannel_releases_hold_but_late_request_after_settlement_is_rejected():
    state = InteractionState()
    request(state, "first", 1.0)
    state.on_user_speech_started(1.6)
    state.complete_final_asr_handoff(1.9, assistant_request_id=None)
    assert state.voice_action_decision("first", now=2.5)[0] == "allow"
    request(state, "second", 3.0)
    state.on_assistant_output_finished(3.2, request_id="second")
    assert state.voice_action_decision("second", now=4.0)[0] != "allow"


@pytest.mark.parametrize(
    "names",
    [
        ["create_timed_reminder"],
        ["manage_timed_reminder"],
        ["open_installed_macos_app"],
        ["open_installed_windows_app"],
        ["respond_to_work_interaction"],
        ["start_background_work"],
        ["correct_background_work"],
        ["weather_overview", "start_background_work"],
        ["some_new_tool"],
    ],
)
def test_superseded_voice_batch_is_stopped_before_the_first_tool(names):
    agent = _build_agent(RecordingClient([]))
    agent._voice_action_broker = SimpleNamespace(authorize=lambda **_: "superseded")
    agent._tool_call_orchestrator = SimpleNamespace(
        prepare=lambda **_: pytest.fail("过时语音不得进入工具 prepare")
    )
    events = list(
        agent._handle_tool_calls(
            tool_calls=[_tool_call(f"call-{i}", name) for i, name in enumerate(names)],
            character_card=CHARACTER_CARD,
            streamvox_model="",
            current_user_text="六点提醒我",
            current_time="2026-12-22 01:00:00 UTC+08:00",
            current_user_message=None,
            interaction_session_id="session-1",
            execution_context=_execution_context(),
            environment_snapshot=None,
            visible_parts=[],
            emit_batch_waiting_phrase=False,
            cancellation_event=Event(),
            request_trace=ForegroundRequestTrace("six", "gen-a", "final_asr"),
            tool_followup_visible_dialogue=(),
        )
    )
    assert not events


def test_no_microphone_guard_roundtrip_for_lookups_or_emergency_cancel():
    from companion.realtime.voice_actions import requires_voice_release

    for name in (
        "weather_overview",
        "weather_forecast",
        "lookup_current_fact",
        "analyze_deeply",
        "recall_task_memory",
        "load_recent_image_for_foreground",
        "cancel_activity",
    ):
        assert not requires_voice_release([_tool_call("1", name)])
    assert requires_voice_release(
        [_tool_call("a", "weather_overview"), _tool_call("b", "start_background_work")]
    )


def test_control_roundtrip_is_scoped_to_the_current_generation_and_is_never_public():
    from queue import Queue

    from companion.realtime.assistant_child_runtime import AssistantChildRuntime
    from companion.realtime.assistant_process import _process_assistant_control_command
    from companion.realtime.assistant_process_bridge import AssistantProcessBridge
    from companion.realtime.voice_actions import VoiceActionBroker

    window = InteractionState()
    request(window, "first", 0.0)
    outbound = []
    public = Queue()
    checks = []

    def deliver(command, *, runtime_epoch):
        assert runtime_epoch == 7
        checks.append(command)
        _process_assistant_control_command(command, child)

    client = SimpleNamespace(
        current_epoch=7, drain_events=lambda: outbound, submit_control_command_for_epoch=deliver
    )
    bridge = AssistantProcessBridge(
        assistant_runtime=client,
        assistant_request_queue=Queue(),
        assistant_control_queue=Queue(),
        event_queue=public,
        audio_output_scheduler=object(),
        voice_action_decider=lambda req: window.voice_action_decision(req, now=5.0),
    )

    def emit(event):
        from dataclasses import replace

        outbound[:] = [replace(event, runtime_epoch=7)]
        bridge.drain_assistant_runtime_once()

    broker = VoiceActionBroker(emit_event=emit, timeout_seconds=0.2)
    child = AssistantChildRuntime(runner=object(), voice_action_broker=broker)
    assert broker.authorize(request_id="first", generation_id="gen-A", cancellation_event=Event()) == "allow"
    assert broker.authorize(request_id="first", generation_id="gen-B", cancellation_event=Event()) != "allow"
    assert public.empty() and len(checks) == 2


def test_guard_without_response_never_releases_a_write():
    from companion.realtime.voice_actions import VoiceActionBroker

    stalled = VoiceActionBroker(emit_event=lambda _: None, timeout_seconds=0.01)
    assert stalled.authorize(request_id="r", generation_id="g", cancellation_event=Event()) == "unavailable"


@pytest.mark.parametrize("text", ["停。", "先别发！", "等一下", "不对", "算了", "取消", "别执行", "Stop!"])
@pytest.mark.parametrize("frames", [10, 24])
async def test_local_stop_while_tool_is_pending_does_not_create_another_request(text, frames):
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "pending", 1.0)
    await s.frames(frames)
    assert state.voice_action_decision("pending", now=2.3)[0] == "wait"
    await s.finish(text)
    assert state.voice_action_decision("pending", now=3.8)[0] == "stopped"
    assert not s.requests and not s.cancellations
    assert s.resolved[0][1] is None


@pytest.mark.parametrize(
    "text,frames,outcome",
    [
        ("嗯嗯", 22, "allow"),
        ("嗯嗯", 10, "allow"),
        ("改成七点", 12, "stopped"),
        ("允许付款", 10, "stopped"),
        ("不", 21, "stopped"),
    ],
)
async def test_pending_request_backchannel_and_ambiguous_short_controls(text, frames, outcome):
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "pending", 1.0)
    await s.frames(frames)
    await s.finish(text)
    assert state.voice_action_decision("pending", now=4.0)[0] == outcome
    assert not s.requests and not s.cancellations


async def test_correction_makes_old_tool_ineligible_and_marks_new_context():
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "six", 1.0)
    requests = []
    s.worker.assistant_request_submitter = lambda req: requests.append(req) or True
    await s.frames(24)
    await s.finish("不对，改成七点。")
    assert state.voice_action_decision("six", now=4.0)[0] == "superseded"
    assert len(requests) == 1
    correction = requests[0]
    assert correction.user_text == "不对，改成七点。"
    assert correction.foreground_context.get("revises_pending_voice") is True
    assert state.voice_action_decision(correction.request_id, now=4.0)[0] == "allow"


async def test_new_request_cannot_be_canceled_by_stop_spoken_while_old_one_pending():
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "six", 1.0)
    await s.frames(24)
    request(state, "seven", 1.9)
    await s.finish("等一下")
    assert state.voice_action_decision("seven", now=4.0)[0] == "allow"
    assert not s.requests


def test_followup_prompt_limits_previous_unreleased_operation_to_context():
    from companion.prompt.builder import PromptBuilder, PromptBuildInput

    messages = PromptBuilder().build(
        PromptBuildInput(
            current_user_text="改到明天七点",
            character_card=CHARACTER_CARD,
            foreground_context={"revises_pending_voice": True},
        )
    )
    assert messages[-1]["content"] == "改到明天七点"
    assert any(
        m["role"] == "system" and "上一条语音" in m["content"] and "未执行" in m["content"] for m in messages
    )


@pytest.mark.parametrize("text,expected", [("嗯嗯。", "allow"), ("等一下！", "stopped"), ("别发", "stopped")])
async def test_pending_local_control_has_short_grace_even_when_endpoint_has_low_confidence(text, expected):
    from companion.realtime.asr_scheduler import EndpointEouResult

    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False, finished=False)
    state = s.runtime.interaction_state
    request(state, "pending", 1.0)
    await s.frames(20)
    s.partial(text)
    assert not any(e.type.startswith("user.") for e in s.events.queue)
    await s.frames(7, speech=False)
    snapshot = s.endpoints.pop()
    snapshot.pop("pcm16")
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [
        EndpointEouResult(text=text, eou_probability=0.01, **snapshot)
    ]
    s.worker._drain_endpoint_eou_results()
    await s.frames(7, speech=False)
    assert len(s.resolved) == 1 and not s.requests
    assert state.voice_action_decision("pending", now=3.0)[0] == expected


@pytest.mark.parametrize(
    "failure", ["empty", "final_asr_failed", "final_asr_submit_rejected", "room_disconnected", "track_switched"]
)
async def test_lost_utterance_never_silently_releases_waiting_operation(failure):
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "pending", 1.0)
    await s.frames(26)
    if failure == "empty":
        await s.finish("")
    else:
        s.runtime.reset_wakeword_provider = lambda: None
        s.worker._reset_input_buffers(reason=failure)
    assert state.voice_action_decision("pending", now=4.0)[0] not in {"allow", "wait"}


def test_completed_request_cannot_be_rearmed_by_late_playout_start():
    state = InteractionState()
    request(state, "retired", 1.0)
    assert state.on_assistant_output_finished(1.4, request_id="retired")
    state.register_assistant_request(1.6, request_id="retired")
    assert state.voice_action_decision("retired", now=4.0)[0] != "allow"


async def test_control_during_first_vad_frames_cant_stop_a_later_pending_utterance():
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "old", 1.0)
    await s.frames(2)
    request(state, "new", 1.1)
    await s.frames(20)
    await s.finish("停")
    assert state.voice_action_decision("new", now=3.0)[0] == "allow"


@pytest.mark.parametrize("name", ["minutes.md", "mail-draft.txt"])
def test_revised_voice_work_commits_only_the_new_local_file_once(tmp_path, name):
    """使用真正的工具编排和提交事务，以隔离的本机文件写入模拟后台工作。"""
    from companion.realtime.assistant_events import VoiceActionDecisionCommand
    from companion.realtime.voice_actions import VoiceActionBroker

    from backend.tests.core.test_foreground_tool_continuation import (
        _commit_tool_events,
        _install_accepting_background_executor,
    )

    state = InteractionState()
    request(state, "first", 1.0)
    checks = []

    def emit(event):
        rid = event.payload["request_id"]
        checks.append(rid)
        if len(checks) == 1:
            state.on_user_speech_started(1.6)
            status, delay = state.voice_action_decision(rid, now=2)
            assert status == "wait"
            state.complete_final_asr_handoff(2.1, assistant_request_id="revised")
        else:
            status, delay = state.voice_action_decision(rid, now=4.0)
        broker.apply_decision(VoiceActionDecisionCommand(**event.payload, result=status, retry_after=delay))

    broker = VoiceActionBroker(emit_event=emit, timeout_seconds=2)
    agent = _build_agent(RecordingClient([]))
    agent._voice_action_broker = broker
    _install_accepting_background_executor(agent)
    executor = agent._background_agent_activity_executor
    real_commit = executor.commit_prepared
    writes = []

    def dispatch(rid, goal):
        def write(activity_id):
            outcome = real_commit(activity_id)
            writes.append(goal)
            with (tmp_path / name).open("a", encoding="utf-8") as output:
                output.write(goal)
            return outcome

        executor.commit_prepared = write
        return list(
            _commit_tool_events(
                agent._handle_tool_calls(
                    tool_calls=[_tool_call(rid, "start_background_work", {"goal": goal, "deliverable": True})],
                    character_card=CHARACTER_CARD,
                    streamvox_model="",
                    current_user_text=goal,
                    current_time="2026-12-22 01:00:00 UTC+08:00",
                    current_user_message=None,
                    interaction_session_id="session-1",
                    execution_context=_execution_context(),
                    environment_snapshot=None,
                    visible_parts=["我来处理。"],
                    emit_batch_waiting_phrase=False,
                    cancellation_event=Event(),
                    request_trace=ForegroundRequestTrace(rid, "g-" + rid, "final_asr"),
                    tool_followup_visible_dialogue=(),
                )
            )
        )

    assert not dispatch("first", "原定六点")
    assert not list(tmp_path.iterdir())
    assert dispatch("revised", "改成七点")
    assert not dispatch("revised", "改成七点")
    assert writes == ["改成七点"]
    assert (tmp_path / name).read_text(encoding="utf-8") == "改成七点"
