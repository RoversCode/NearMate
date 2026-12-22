"""续说按真实下行进度定位，隔离角色、会话，绝不重做工具。"""

from __future__ import annotations

from dataclasses import replace
from queue import Queue
from types import SimpleNamespace

import pytest
from companion.llm.foreground_models import ForegroundModelStreamChunk
from companion.prompt.builder import PromptBuilder
from companion.realtime.assistant_events import (
    AssistantRequest,
    CancelCurrentGenerationCommand,
    RuntimeEvent,
)
from companion.realtime.speech_resume import SpeechResumeBuffer, is_resume_phrase

from backend.tests.core.test_foreground_tool_continuation import (
    CHARACTER_CARD,
    RecordingClient,
    _build_agent,
    _tool_call,
)

START = "沿着海边的小路一直向前走，就会看到一座白色的灯塔。"
MIDDLE = "灯塔旁边有一家很好找的小咖啡店。"
END = "穿过咖啡店，就能看见一片橘红色的晚霞。"
ALL = START + MIDDLE + END


def req(text="给我讲个故事", name="A", **kwargs):
    return replace(
        AssistantRequest(
            request_id=name,
            source_session_id="voice",
            interaction_session_id="session",
            character_card=CHARACTER_CARD,
            user_call_name="主人",
            user_self_intro="",
            user_extra_notes="",
            user_text=text,
            source="final_asr",
            source_turn_id="t",
            requested_at=1,
        ),
        **kwargs,
    )


def event(kind, request_id="A", generation_id="g", **kw):
    return RuntimeEvent(
        type="assistant." + kind,
        source="assistant_runtime",
        payload={"request_id": request_id, "generation_id": generation_id, **kw},
    )


def cut(at=5.0, name="A", generation_id="g", reason="barge_in"):
    return CancelCurrentGenerationCommand(
        generation_id=generation_id, request_id=name, issued_at=at, reason=reason
    )


def story(*, complete=True, source="final_asr", request=None, now=lambda: 5.1):
    b = SpeechResumeBuffer(now=now)
    b.register(request or req(source=source))
    b.observe(event("text_chunk", text=START))
    b.observe(event("text_chunk", text=MIDDLE))
    if complete:
        b.observe(event("text_chunk", text=END))
        b.observe(event("text_final", text=ALL))
    b.publishing(event("audio_chunk", speech_offset=0), starts_at=1)
    b.publishing(event("audio_chunk", speech_offset=len(START)), starts_at=4)
    if complete:
        b.publishing(event("audio_chunk", speech_offset=len(START + MIDDLE)), starts_at=5.5)
    return b


@pytest.mark.parametrize(
    "text",
    [
        "继续",
        "继续说。",
        "接着讲吧",
        "刚刚讲到哪了，继续",
        "接着刚才继续说。",
        "从刚才停的地方继续",
        "你接着说",
        "继续刚才没说完的内容",
        "Continue speaking!",
        "go on",
    ],
)
def test_resume_words_replay_from_the_partially_heard_sentence(text):
    b = story()
    b.interrupt(cut())
    assert b.can_resume()
    resume = b.prepare(req(text, "B", source="text_input"))
    assert resume.direct_output_text == MIDDLE + END
    assert resume.user_text == text
    assert b.can_resume()  # 拒绝入队时还可以重试。
    b.register(resume)
    assert not b.can_resume()


@pytest.mark.parametrize(
    "text",
    [
        "继续刚才的任务",
        "继续发邮件",
        "继续说一下现在的天气",
        "继续执行",
        "接着刚才创建提醒",
        "继续付款",
        "别继续说",
        "停止",
    ],
)
def test_real_user_requests_are_not_swallowed_by_speech_resume(text):
    b = story()
    b.interrupt(cut())
    original = req(text, "B")
    assert not is_resume_phrase(text)
    assert b.prepare(original) is original
    assert b.can_resume()


def test_a_second_interruption_resumes_within_the_remaining_answer():
    b = story()
    b.interrupt(cut())
    second = b.prepare(req("继续", "B"))
    b.register(second)
    b.observe(event("text_chunk", "B", "g2", text=second.direct_output_text))
    b.observe(event("text_final", "B", "g2", text=second.direct_output_text))
    b.publishing(event("audio_chunk", "B", "g2", speech_offset=0), starts_at=6)
    b.publishing(event("audio_chunk", "B", "g2", speech_offset=len(MIDDLE)), starts_at=9)
    b.interrupt(cut(10, "B", "g2"))
    assert b.prepare(req("接着说", "C")).direct_output_text == END


def test_discard_stale_and_finished_events_preserve_intervening_question():
    b = story()
    b.interrupt(cut(generation_id="late"))
    assert not b.can_resume()
    b.interrupt(cut())
    b.register(req("现在几点", "B"))
    b.observe(event("text_chunk", "B", "gB", text="现在是八点"))
    b.finished("B")
    b.observe(event("text_final", text="迟到"))
    b.interrupt(cut(9, "B", "gB"))
    assert b.prepare(req("继续说", "C")).direct_output_text == MIDDLE + END


@pytest.mark.parametrize(
    "source", ["system_notice", "timed_reminder_notice", "self_reflection_recovery", "self_reflection_entry"]
)
def test_notices_and_internal_output_never_resume(source):
    b = story(source=source)
    b.interrupt(cut())
    assert not b.can_resume()


def test_no_direct_confirmation_or_unplayed_content_is_remembered():
    b = story(request=req(direct_output_text="已经允许。"))
    b.interrupt(cut())
    assert not b.can_resume()
    b = SpeechResumeBuffer()
    b.register(req())
    b.observe(event("text_chunk", text=ALL))
    b.interrupt(cut())
    assert not b.can_resume()


def test_expiry_and_character_and_session_boundaries():
    clock = [5.0]
    b = story(now=lambda: clock[0])
    b.interrupt(cut())
    clock[0] += 601
    assert not b.can_resume()
    card = CHARACTER_CARD.model_copy(
        update={"meta": CHARACTER_CARD.meta.model_copy(update={"card_id": "second"})}
    )
    for other in (req("接着说", "B", character_card=card), req("接着说", "B", interaction_session_id="other")):
        b = story()
        b.interrupt(cut())
        assert START not in str(b.prepare(other))
        assert MIDDLE not in str(b.prepare(other))
        b.register(other)
        assert not b.can_resume()


def test_audio_just_enqueued_may_not_yet_have_reached_the_listener():
    b = story()
    b.interrupt(cut(at=4.02))
    assert b.prepare(req("接着说", "B")).direct_output_text == ALL


def test_no_cache_explicit_speech_control_cannot_trigger_actions():
    b = SpeechResumeBuffer()
    reply = b.prepare(req("接着刚才继续说", "B"))
    assert "没有" in reply.direct_output_text
    ordinary = req("继续", "C")
    assert b.prepare(ordinary) is ordinary


@pytest.mark.parametrize("bad_tool", [False, True])
def test_interrupted_early_stream_can_finish_only_with_tools_disabled(bad_tool):
    b = story(complete=False)
    b.interrupt(cut())
    followup = b.prepare(req("接着说", "B"))
    assert not followup.direct_output_text
    client = RecordingClient(
        [
            ForegroundModelStreamChunk(
                kind="tool_calls", tool_calls=[_tool_call("call", "create_timed_reminder")]
            )
        ]
        if bad_tool
        else [ForegroundModelStreamChunk(kind="text_delta", text=END)]
    )
    agent = _build_agent(client)
    agent._prompt_builder = PromptBuilder()
    agent._handle_tool_calls = lambda **_: pytest.fail("续说不能重新调用工具")
    output = list(
        agent.stream_user_text(
            followup.user_text,
            now=6,
            interaction_session_id="session",
            character_card=CHARACTER_CARD,
            user_call_name="用户",
            user_self_intro="",
            user_extra_notes="",
            foreground_context=followup.foreground_context,
        )
    )
    assert not client.calls[0]["tools"] and client.calls[0]["intent"].tool_mode == "forbid"
    messages = str(client.calls[0]["messages"])
    assert START in messages and MIDDLE in messages
    assert any(e.type == "assistant.text_final" for e in output)
    if not bad_tool:
        assert any(END in str(e.payload) for e in output)


async def test_queue_delay_and_bridge_cancellation_use_the_same_clock():
    import base64
    from unittest.mock import AsyncMock

    from companion.realtime.assistant_audio_output import (
        AssistantAudioOutputScheduler,
        QueuedAssistantAudioEvent,
    )
    from companion.realtime.assistant_process_bridge import AssistantProcessBridge
    from companion.realtime.media_tracks import AssistantAudioPublisher

    b = SpeechResumeBuffer(now=lambda: 5.1)
    b.register(req())
    events = [event("text_chunk", text=ALL), event("text_final", text=ALL)]
    clock = [1.0]
    scheduler = AssistantAudioOutputScheduler(event_queue=Queue(), speech_resume=b, now=lambda: clock[0])
    scheduler._publisher = AssistantAudioPublisher(
        SimpleNamespace(queued_duration=0.75, capture_frame=AsyncMock())
    )
    bridge = AssistantProcessBridge(
        assistant_runtime=SimpleNamespace(drain_events=lambda: events, submit_control_command=lambda c: None),
        assistant_request_queue=Queue(),
        assistant_control_queue=Queue(),
        event_queue=Queue(),
        audio_output_scheduler=scheduler,
        speech_resume=b,
    )
    bridge.drain_assistant_runtime_once()
    for stamp, offset in ((1, 0), (3, len(START)), (4.7, len(START + MIDDLE))):
        clock[0] = stamp
        chunk = event(
            "audio_chunk",
            speech_offset=offset,
            sample_rate=24000,
            pcm16_b64=base64.b64encode(bytes(480)).decode(),
        )
        await scheduler._publish_audio_chunk(QueuedAssistantAudioEvent(chunk, 0))
    bridge.assistant_control_queue.put(cut())
    bridge.bridge_assistant_control_commands_once()
    assert b.prepare(req("继续说", "C")).direct_output_text == MIDDLE + END


def test_direct_resume_never_resubmits_previous_tool_exchange_and_can_pause_twice():
    from companion.realtime.assistant_generation import TtsSegmentWorkItem
    from companion.realtime.assistant_output_lanes import AssistantOutputLanes

    from backend.tests.core.test_assistant_tts_normalization_integration import (
        RecordingTtsProvider,
    )

    client = RecordingClient([])
    agent = _build_agent(client)
    agent._session_context.record_assistant_reply(content="不应重新提交之前一轮")
    lanes = AssistantOutputLanes(
        agent=agent, tts_provider=RecordingTtsProvider("voxcpm2-gguf"), now=lambda: 1.0
    )
    b = story()
    b.interrupt(cut(at=2.0))
    request = b.prepare(req("继续", "B"))
    lanes.start_request(request)
    lanes._run_llm_generation(lanes._request_queue.get_nowait().context)
    events = lanes.drain_events(limit=100)
    final = next(e for e in events if e.type == "assistant.text_final")
    assert not client.calls
    assert [m["content"] for m in final.payload["memory_commit"]["messages"]] == [ALL]
    segments = []
    while isinstance(item := lanes._tts_queue.get_nowait(), TtsSegmentWorkItem):
        segments.append(item.speech_offset)
    assert segments == [0, len(START), len(START + MIDDLE)]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("继续", True),
        ("接着说", True),
        ("Continue!", True),
        ("继续执行", False),
        ("同意", False),
        ("发送", False),
    ],
)
async def test_short_voice_phrase_can_only_resume_speech_in_the_same_session(text, expected):
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(playing=False, finished=False)
    b = story()
    b.interrupt(cut())
    s.worker.speech_resume_available = b.can_resume
    submitted = []
    s.worker.assistant_request_submitter = lambda r: submitted.append(r) or True
    await s.frames(11)
    await s.finish(text)
    assert len(submitted) == int(expected)
    if expected:
        assert submitted[0].foreground_context["speech_resume_only"] is True
        # 提交瞬间缓存若刚好过期或换角，也不能放行给有工具能力的普通请求。
        assert "没有" in SpeechResumeBuffer().prepare(submitted[0]).direct_output_text


async def test_short_resume_probe_respects_speaker_verification():
    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    s = VoiceSession(
        playing=False, speaker=SimpleNamespace(verify=lambda _: SimpleNamespace(best_similarity=0.1))
    )
    s.worker.speech_resume_available = lambda: True
    await s.frames(11)
    await s.finish("继续")
    assert not s.requests


def test_text_turn_always_has_a_material_context_even_without_attachments():
    b = story()
    b.interrupt(cut())
    typed = req(
        "接着刚才继续说。",
        "B",
        source="text_input",
        turn_material_context_id="empty",
        foreground_context={"has_base_material_inputs": False},
    )
    assert b.prepare(typed).direct_output_text == MIDDLE + END
    attached = replace(typed, foreground_context={"has_base_material_inputs": True})
    assert b.prepare(attached) is attached


def test_waiting_acknowledgement_is_never_a_story_to_resume():
    b = SpeechResumeBuffer(now=lambda: 4)
    b.register(req())
    b.observe(event("text_chunk", text="我先去看看。", tts_delivery="immediate"))
    b.publishing(event("audio_chunk", speech_offset=0), starts_at=1)
    b.interrupt(cut(at=3))
    assert not b.can_resume()


@pytest.mark.parametrize(
    "text",
    [
        "继续刚才那一句",
        "继续刚才那句话",
        "接着刚才的话说",
        "接着刚才没说完的讲",
        "刚才没说完，继续说",
        "把刚才没讲完的说完",
        "从刚才被打断的地方继续",
        "请接着往下讲",
    ],
)
def test_spoken_references_to_interrupted_sentence_are_not_new_tasks(text):
    b = story()
    b.interrupt(cut())
    assert b.prepare(req(text, "B")).direct_output_text == MIDDLE + END
