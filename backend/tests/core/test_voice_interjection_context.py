"""同样的语音文字在不同会话条件下不能被无差别消费。"""

from __future__ import annotations

from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from companion.core.application.assistant_request_context_preparer import (
    AssistantRequestContextPreparer,
)
from companion.llm.foreground_models import ForegroundModelStreamChunk
from companion.llm.output_policies import LlmProtocolLeakError
from companion.personal_memory.conversation import MemoryConversation
from companion.prompt.builder import PromptBuilder
from companion.realtime.asr_scheduler import (
    AsrScheduler,
    EndpointEouResult,
    EndpointEouSnapshot,
    FinalAsrResult,
    FinalAsrSnapshot,
    PartialAsrResult,
    PartialAsrSnapshot,
)
from companion.realtime.livekit_media_session import LiveKitMediaSession
from companion.realtime.speech_resume import SpeechResumeBuffer

from backend.tests.core.test_foreground_tool_continuation import (
    CHARACTER_CARD,
    RecordingClient,
    _build_agent,
    _tool_call,
)
from backend.tests.core.test_interjection_acoustics import ting, two_syllables
from backend.tests.core.test_realtime_voice_overlap import VoiceSession
from backend.tests.core.test_speech_resume import event, req
from backend.tests.core.test_voice_action_window import request


def _fields(snapshot):
    return {k: v for k, v in snapshot.items() if k != "pcm16"}


def partial(session, text, cue):
    result = PartialAsrResult(**_fields(session.partials[-1]), text=text, acoustic_cue=cue)
    session.worker.asr_scheduler.drain_completed = lambda: [result]
    session.worker._drain_partial_asr_results()


async def finish(session, text, cue, *, resume=False):
    await session.frames(14, speech=False)
    if session.endpoints:
        result = EndpointEouResult(
            **_fields(session.endpoints.pop()), text=text, acoustic_cue=cue, eou_probability=0.05
        )
        session.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [result]
        session.worker._drain_endpoint_eou_results()
        if not resume:
            await session.frames(7, speech=False)
    else:
        result = FinalAsrResult(**_fields(session.finals.pop()), text=text, acoustic_cue=cue)
        session.worker.asr_scheduler.drain_completed_final = lambda: [result]
        session.worker._drain_final_asr_results()


def test_acoustic_cue_follows_its_own_asr_snapshot_without_rewriting_text():
    provider = SimpleNamespace(
        transcribe_partial=AsyncMock(return_value=SimpleNamespace(text="永恒。")),
        transcribe_final=AsyncMock(side_effect=["硬横。", "听一下。"]),
    )
    scheduler = AsrScheduler(
        asr_provider=provider, text_eou_provider=SimpleNamespace(predict_end_probability=lambda _: 0.1)
    )
    hum = two_syllables()
    spoken = ting()
    fields = {"turn_id": "t", "input_track_generation": 2, "submitted_at": 0.01}
    p = scheduler._run_partial_sync(PartialAsrSnapshot(**fields, pcm16=hum, byte_count=len(hum)))
    e = scheduler._run_endpoint_eou_sync(EndpointEouSnapshot(**fields, pcm16=hum, byte_count=len(hum)))
    f = scheduler._run_final_sync(FinalAsrSnapshot(**fields, pcm16=spoken, byte_count=len(spoken)))
    assert (p.text, e.text, f.text) == ("永恒。", "硬横。", "听一下。")
    assert (p.acoustic_cue, e.acoustic_cue, f.acoustic_cue) == ("hummed_ack", "hummed_ack", "rising_ting")
    assert provider.transcribe_final.await_count == 2


@pytest.mark.parametrize("finished", [True, False])
@pytest.mark.parametrize("text", ["听一下。", "聽一下"])
async def test_clear_rising_tone_during_playout_stops_once_without_another_request(finished, text):
    s = VoiceSession(finished=finished)
    await s.frames(24)
    partial(s, text, "rising_ting")
    assert len(s.cancellations) == 1
    await finish(s, text, "rising_ting")
    assert len(s.cancellations) == 1
    assert not s.requests
    assert s.resolved == [("turn-1", None)]
    assert not any(e.type in {"user.final_transcript", "user.partial_transcript"} for e in s.events.queue)


@pytest.mark.parametrize("finished", [True, False])
async def test_hum_which_decodes_like_a_word_does_not_cancel_even_at_partial(finished):
    s = VoiceSession(finished=finished)
    await s.frames(20)
    partial(s, "永恒。", "hummed_ack")
    assert not s.cancellations
    await finish(s, "硬横。" if finished else "永恒。", "hummed_ack")
    assert not s.cancellations and not s.requests
    assert s.resolved and s.runtime.interaction_state.turn_state == "speaking"


@pytest.mark.parametrize(
    "initial,first_cue,final,final_cue",
    [
        ("万恒。", "nasal_pair", "永恒。", "hummed_ack"),
        ("永恒。", "hummed_ack", "哦，行。", "nasal_pair"),
        ("暗红。", "nasal_pair", "欧阳。", "nasal_pair"),
    ],
)
async def test_ambiguous_two_note_interjection_can_change_spelling_without_interrupting(
    initial, first_cue, final, final_cue
):
    s = VoiceSession(finished=False)
    await s.frames(20)
    partial(s, initial, first_cue)
    assert not s.cancellations
    await finish(s, final, final_cue)
    assert not s.cancellations and not s.requests
    assert not any(e.type.startswith("user.") for e in s.events.queue)


@pytest.mark.parametrize("early", [None, "万恒。"])
async def test_a_name_is_preserved_without_corroboration(early):
    s = VoiceSession()
    await s.frames(24)
    if early:
        partial(s, early, "nasal_pair")
        assert not s.cancellations
    await finish(s, "万恒。", None if early else "nasal_pair")
    assert s.requests == ["万恒。"] and len(s.cancellations) == 1


async def test_a_two_note_partial_does_not_discard_a_full_name_or_request():
    s = VoiceSession()
    await s.frames(20)
    partial(s, "欧阳。", "nasal_pair")
    assert not s.cancellations
    await s.frames(20)
    await finish(s, "欧阳的书怎么写？", None)
    assert s.requests == ["欧阳的书怎么写？"] and len(s.cancellations) == 1


@pytest.mark.parametrize(
    "text, cue", [("听一下。", "rising_ting"), ("硬横。", "hummed_ack"), ("永恒。", "hummed_ack")]
)
async def test_idle_voice_is_never_rewritten_or_ignored(text, cue):
    s = VoiceSession(playing=False)
    await s.frames(24)
    await finish(s, text, cue)
    assert not s.cancellations and s.requests == [text]


@pytest.mark.parametrize("text", ["听一下。", "永恒。", "硬横。", "平衡。", "请听一下。", "我想听一下。"])
async def test_text_without_a_reliable_audio_cue_remains_an_ordinary_interruption(text):
    s = VoiceSession()
    await s.frames(24)
    s.partial(text)
    await s.finish(text)
    assert len(s.cancellations) == 1 and s.requests == [text]


async def test_spaced_n_needs_an_earlier_acknowledgement_and_confirmed_sound():
    s = VoiceSession()
    await s.frames(20)
    s.partial("嗯。")
    await s.frames(10)
    s.partial("n")
    await finish(s, "n n", "nasal_pair")
    assert not s.requests and not s.cancellations and s.resolved
    assert not any(e.type.startswith("user.") for e in s.events.queue)


@pytest.mark.parametrize("early,final,cue", [
    ("n", "n n", "nasal_pair"),
    ("嗯。", "n n", None),
    ("嗯。", "N N", "nasal_pair"),
    ("嗯。", "n n 是什么意思？", "nasal_pair"),
])
async def test_spaced_n_without_corroboration_stays_literal(early, final, cue):
    s = VoiceSession()
    await s.frames(23)
    s.partial(early)
    await finish(s, final, cue)
    assert s.requests == [final] and len(s.cancellations) == 1


async def test_followup_after_ambiguous_partial_keeps_the_whole_request():
    s = VoiceSession(finished=False)
    await s.frames(23)
    partial(s, "听一下。", "rising_ting")
    await finish(s, "听一下。", "rising_ting", resume=True)
    assert not s.requests and not s.resolved
    await s.frames(24)
    await s.finish("听一下这段录音，把时间改成七点。")
    assert s.requests == ["听一下这段录音，把时间改成七点。"]
    assert len(s.cancellations) == 1


async def test_a_hum_prefix_does_not_consume_a_later_correction():
    s = VoiceSession()
    await s.frames(20)
    partial(s, "永恒。", "hummed_ack")
    assert not s.cancellations
    await s.frames(25)
    await s.finish("嗯哼，继续讲。")
    assert s.requests == ["嗯哼，继续讲。"] and len(s.cancellations) == 1


async def test_withdrawal_of_an_unreleased_action_is_local():
    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "old", 1)
    await s.frames(23)
    await finish(s, "听一下。", "rising_ting")
    assert state.voice_action_decision("old", now=4)[0] == "stopped"
    assert not s.requests and not s.cancellations


async def test_speech_recognition_evidence_does_not_override_speaker_verification():
    speaker = SimpleNamespace(verify=lambda _: SimpleNamespace(best_similarity=0.02))
    s = VoiceSession(speaker=speaker)
    await s.frames(16)
    partial(s, "听一下。", "rising_ting")
    assert not s.cancellations
    await s.frames(5)
    await s.frames(14, speech=False)
    assert not s.requests and not s.cancellations


async def test_stale_control_cannot_interrupt_the_next_generation():
    s = VoiceSession()
    await s.frames(22)
    s.play("B")
    partial(s, "听一下。", "rising_ting")
    await finish(s, "听一下。", "rising_ting")
    assert not s.cancellations and not s.requests


def test_a_listening_offer_is_scoped_to_the_active_request_and_generation():
    b = SpeechResumeBuffer()
    b.register(req())
    b.observe(event("text_chunk", text="要不要先听一下这段录音？"))
    assert b.expects_listening(("A", "g"))
    assert not b.expects_listening(("other", "g"))
    assert not b.expects_listening(("A", "other"))
    b.finished("A")
    assert not b.expects_listening(("A", "g"))
    b.register(req("给我讲个好听的故事", "other"))
    assert not b.expects_listening(("other", None))
    b.register(replace(req("这段怎么样", "clip"), foreground_context={"has_base_material_inputs": True}))
    assert b.expects_listening(("clip", None))


@pytest.mark.parametrize(
    "text,expected",
    [
        ("这首曲子你想听吗？", True),
        ("放给你听好不好？", True),
        ("要不要聽一下剛才那段錄音？", True),
        ("可以試聽一段。", True),
        ("故事还没说完，要听听吗？", True),
        ("听懂了吗？", False),
        ("听说这家店的面很好吃。", False),
        ("这段故事听起来很有趣。", False),
        ("好听的歌有很多。", False),
    ],
)
def test_listening_offers_are_more_specific_than_mentioning_hearing(text, expected):
    b = SpeechResumeBuffer()
    b.register(req())
    b.observe(event("text_chunk", text=text))
    assert b.expects_listening(("A", "g")) is expected


@pytest.mark.parametrize("kind", ["audio", "video", "mixed_or_document", "text"])
def test_only_playable_attachments_create_a_listening_context(kind):
    b = SpeechResumeBuffer()
    context = {
        "has_base_material_inputs": True,
        "active_turn_material_context": {
            "attachments": [{"media_class": kind, "display_name": "录音记录"}],
        },
    }
    b.register(replace(req(), foreground_context=context))
    assert b.expects_listening(("A", None)) is (kind in {"audio", "video"})


def test_a_later_queued_offer_is_not_already_audible():
    now = [2]
    b = SpeechResumeBuffer(now=lambda: now[0])
    b.register(req())
    first = "海边有座灯塔，旁边有一间咖啡店。"
    b.observe(event("text_chunk", text=first + "要不要听一下海浪的声音？"))
    b.publishing(event("audio_chunk", speech_offset=0), starts_at=1)
    b.publishing(event("audio_chunk", speech_offset=len(first)), starts_at=6)
    assert not b.expects_listening(("A", "g"))
    now[0] = 7
    assert b.expects_listening(("A", "g"))


@pytest.mark.parametrize("staged", [True, False])
async def test_offer_or_pending_audio_protects_a_real_listen_request_through_cancellation(staged):
    s = VoiceSession()
    b = SpeechResumeBuffer()
    b.register(req("讲个故事" if staged else "帮我分析这段录音"))
    session = object.__new__(LiveKitMediaSession)
    session._speech_resume = b
    pending = [SimpleNamespace(media_class="audio")] if staged else []
    session.assistant_request_context_preparer = SimpleNamespace(
        hub=SimpleNamespace(turn_materials=SimpleNamespace(staged_materials=lambda: pending))
    )
    s.worker.listening_context_provider = session._expects_listening
    await s.frames(24)
    partial(s, "听一下。", "rising_ting")
    b.finished("A")
    pending.clear()
    await finish(s, "听一下。", "rising_ting")
    assert len(s.cancellations) == 1 and s.requests == ["听一下。"]


def test_short_prefix_is_only_a_provisional_cue_on_the_partial_asr_path():
    asr = SimpleNamespace(
        transcribe_partial=AsyncMock(return_value=SimpleNamespace(text="听一。")),
        transcribe_final=AsyncMock(return_value="听一。"),
    )
    scheduler = AsrScheduler(asr_provider=asr)
    pcm = ting()
    fields = {
        "turn_id": "t",
        "byte_count": len(pcm),
        "input_track_generation": 0,
        "submitted_at": 2,
        "pcm16": pcm,
    }
    assert scheduler._run_partial_sync(PartialAsrSnapshot(**fields)).acoustic_cue == "rising_ting"
    assert scheduler._run_final_sync(FinalAsrSnapshot(**fields)).acoustic_cue is None


async def test_inferred_stop_prefix_hides_no_full_listening_request():
    s = VoiceSession()
    await s.frames(22)
    partial(s, "听一。", "rising_ting")
    assert not any(e.type == "user.partial_transcript" for e in s.events.queue)
    await s.frames(32)
    await finish(s, "听一下这段钢琴录音", None)
    assert s.requests == ["听一下这段钢琴录音"] and len(s.cancellations) == 1


@pytest.mark.parametrize(
    "text,cue",
    [
        ("听一下这段录音。", "rising_ting"),
        ("听一下？", "rising_ting"),
        ("永恒是什么意思？", "hummed_ack"),
        ("同意执行。", "hummed_ack"),
        ("嗯哼，改成七点。", "hummed_ack"),
    ],
)
async def test_mismatched_cue_cannot_override_complete_user_text(text, cue):
    s = VoiceSession()
    await s.frames(25)
    await finish(s, text, cue)
    assert s.requests == [text] and len(s.cancellations) == 1


async def test_audio_added_after_speech_onset_protects_the_request():
    s = VoiceSession()
    attached = []
    s.worker.listening_context_provider = lambda _: bool(attached)
    await s.frames(24)
    attached.append("audio")
    await finish(s, "听一下。", "rising_ting")
    assert s.requests == ["听一下。"]


async def test_unavailable_optional_context_keeps_ambiguous_input_literal():
    s = VoiceSession()

    def unavailable(_):
        raise RuntimeError("attachments are being switched")

    s.worker.listening_context_provider = unavailable
    await s.frames(24)
    await finish(s, "听一下。", "rising_ting")
    assert s.requests == ["听一下。"]


async def test_a_listening_invitation_never_prevents_an_explicit_stop():
    s = VoiceSession()
    s.worker.listening_context_provider = lambda _: True
    await s.frames(24)
    await s.finish("停一下。")
    assert len(s.cancellations) == 1 and not s.requests


async def test_protected_attention_receives_ambiguous_word_intact():
    from companion.foreground_self_reflection.models import InputDiversionResult

    s = VoiceSession()
    s.worker.input_diversion_port = SimpleNamespace(
        is_attention_active=lambda **_: True,
        divert_final_input=lambda _: InputDiversionResult(
            status="accepted",
            reason="input_diverted_to_episode",
            episode_id="protected",
            history_disposition="unattended_episode",
        ),
    )
    await s.frames(22)
    partial(s, "听一下。", "rising_ting")
    await finish(s, "听一下。", "rising_ting")
    assert not s.cancellations and not s.requests
    finals = [e.payload for e in s.events.queue if e.type == "user.final_transcript"]
    assert len(finals) == 1 and finals[0]["text"] == "听一下。" and finals[0]["episode_id"] == "protected"


@pytest.mark.parametrize("text", ["停一下啊！", "停一下呀", "先暂停一下吧。"])
async def test_polite_ending_retains_earlier_pause_decision(text):
    s = VoiceSession()
    await s.frames(25)
    s.partial("停一下")
    await s.finish(text)
    assert len(s.cancellations) == 1 and not s.requests


@pytest.mark.parametrize("text", ["停一下啊，我还没说完。", "听一下啊！", "停一下吧台的音乐。"])
async def test_polite_ending_cannot_discard_the_rest_of_the_turn(text):
    s = VoiceSession()
    await s.frames(28)
    s.partial("停一下")
    await s.finish(text)
    assert s.requests == [text]


def isolated_preparer():
    profile = {
        "character_card": CHARACTER_CARD,
        "user_call_name": "用户",
        "user_self_intro": "",
        "user_extra_notes": "",
    }
    # 只提供角色资料。不可读取材料、环境、通知、待批准操作或个人记忆。
    return AssistantRequestContextPreparer(
        hub=SimpleNamespace(current_prompt_profile_payload=lambda: profile),
        realtime_input_runtime_owner=SimpleNamespace(),
        personal_memory=SimpleNamespace(),
    )


@pytest.mark.parametrize("text", ["听一下", "聽一下", "永恒", "硬横", "暗横"])
@pytest.mark.parametrize("immediate", [True, False])
async def test_confirmed_literal_short_reply_is_conversation_only_even_after_playout_clears(text, immediate):
    s = VoiceSession()
    received = []
    s.worker.assistant_request_context_preparer = isolated_preparer()
    s.worker.assistant_request_submitter = lambda request: received.append(request) or True
    if immediate:
        s.worker.voice_turn_resolved_handler = None
    await s.frames(16)
    s.partial(text + "。")
    assert len(s.cancellations) == 1
    if immediate:
        s.runtime.interaction_state.current_assistant_output_identity = lambda **_: None
    await s.finish(text)
    assert len(received) == 1
    reply = received[0]
    assert reply.user_text == text and reply.foreground_context == {"short_reply_only": True}
    assert reply.environment_snapshot is reply.turn_material_context_id is reply.frozen_visual_input is None
    assert not reply.activity_progress_references and not reply.derived_from_activity_ids
    memory = MemoryConversation(SimpleNamespace(), lambda: "id")
    assert memory.prepare(reply) is reply
    memory.register(reply)


@pytest.mark.parametrize(
    "hypothesis,final",
    [
        ("听一下", "永恒"),
        ("听一", "听一下"),
        ("同意", "同意"),
        ("记住我喜欢蓝色", "记住我喜欢蓝色"),
        ("允许发送", "允许发送"),
        ("听一下", "发送"),
        (None, "听一下"),
        ("听一下", "听一下？"),
    ],
)
async def test_short_reply_gate_keeps_short_action_and_uncertain_transcripts_out(hypothesis, final):
    s = VoiceSession()
    await s.frames(17)
    if hypothesis:
        s.partial(hypothesis)
    await s.finish(final)
    assert not s.requests


async def test_literal_short_reply_never_targets_a_newer_playout():
    s = VoiceSession()
    await s.frames(16)
    s.partial("听一下。")
    s.play("B")
    await s.finish("听一下。")
    assert [c.request_id for c in s.cancellations] == ["A"]
    assert not s.requests


async def test_short_reply_cannot_promote_a_stop_probe_or_bypass_speaker_verification():
    s = VoiceSession()
    await s.frames(10)
    await s.frames(2, speech=False)
    s.partial("听一下。")
    await s.finish("听一下。")
    assert not s.cancellations and not s.requests
    s = VoiceSession(speaker=SimpleNamespace(verify=lambda _: SimpleNamespace(best_similarity=0.01)))
    await s.frames(17)
    s.partial("听一下。")
    await s.finish("听一下。")
    assert not s.cancellations and not s.requests


@pytest.mark.parametrize("frames", [13, 14, 15])
@pytest.mark.parametrize("finished", [True, False])
async def test_short_codec_boundary_uses_a_level_probe_only_when_confirmed_at_final(frames, finished):
    s = VoiceSession(finished=finished)
    received = []
    s.worker.assistant_request_context_preparer = isolated_preparer()
    s.worker.assistant_request_submitter = lambda req: received.append(req) or True
    await s.frames(frames)
    await s.frames(2, speech=False)
    partial(s, "听一下。", "level_ting")
    assert not s.cancellations and not received
    assert not any(e.type.startswith("user.") for e in s.events.queue)
    await finish(s, "听一下", "level_ting")
    assert len(received) == len(s.cancellations) == 1
    assert received[0].user_text == "听一下"
    assert received[0].foreground_context == {"short_reply_only": True}


@pytest.mark.parametrize(
    "frames,word,cue,final",
    [
        (13, "听一下", "level_ting", "听一下"),
        (15, "听一下", "level_ting", "听一下"),
        (14, "听一下", None, "听一下"),
        (14, "听一下", "level_ting", "允许发送"),
        (15, "听一下", "level_ting", "永恒"),
        (14, "永恒", "level_ting", "永恒"),
        (15, "确认", "level_ting", "确认"),
        (14, "听一", "level_ting", "听一下"),
    ],
)
async def test_probe_without_both_evidence_and_exact_text_stays_local(frames, word, cue, final):
    s = VoiceSession()
    await s.frames(frames)
    await s.frames(2, speech=False)
    partial(s, word, cue)
    await s.finish(final)
    assert not s.cancellations and not s.requests


async def test_short_listen_probe_must_not_interrupt_a_new_outgoing_request():
    s = VoiceSession()
    await s.frames(14)
    await s.frames(2, speech=False)
    partial(s, "听一下", "level_ting")
    s.play("B")
    await s.finish("听一下。")
    assert not s.cancellations and not s.requests


async def test_sounds_shorter_than_400ms_never_open_the_probe_reply_path():
    s = VoiceSession()
    await s.frames(12)
    await s.frames(2, speech=False)
    partial(s, "听一下", "level_ting")
    await finish(s, "听一下。", "level_ting")
    assert not s.cancellations and not s.requests


async def test_confirmed_probe_is_not_an_ordinary_request_if_cancellation_fails():
    s = VoiceSession(playing=False)
    state = s.runtime.interaction_state
    request(state, "six", 1.0)
    s.runtime.apply_assistant_audio_publishing_started(now=s.now, request_id="six", generation_id="g")
    s.worker.assistant_control_submitter = lambda _: False
    await s.frames(14)
    await s.frames(2, speech=False)
    partial(s, "听一下", "level_ting")
    await finish(s, "听一下。", "level_ting")
    assert not s.requests and not any(e.type == "user.final_transcript" for e in s.events.queue)
    assert state.voice_action_decision("six", now=4.5)[0] != "allow"


@pytest.mark.parametrize("bad_tool", [False, True])
def test_short_reply_disallows_tools_even_if_the_provider_ignores_the_restriction(bad_tool):
    chunk = (
        ForegroundModelStreamChunk(
            kind="tool_calls", tool_calls=[_tool_call("call", "create_timed_reminder")]
        )
        if bad_tool
        else ForegroundModelStreamChunk(kind="text_delta", text="你想让我听什么？")
    )
    client = RecordingClient([chunk])
    agent = _build_agent(client)
    agent._prompt_builder = PromptBuilder()
    agent._foreground_tools.tool_schemas = lambda **_: []
    agent._handle_tool_calls = lambda **_: pytest.fail("短句无权调用工具")
    events = list(
        agent.stream_user_text(
            "听一下。",
            now=7,
            interaction_session_id="session",
            character_card=CHARACTER_CARD,
            user_call_name="用户",
            user_self_intro="",
            user_extra_notes="",
            foreground_context={"short_reply_only": True},
        )
    )
    assert not client.calls[0]["tools"] and client.calls[0]["intent"].tool_mode == "forbid"
    assert "简短语音" in str(client.calls[0]["messages"])
    assert any(e.type == "assistant.text_final" for e in events)
    assert any(("再说" if bad_tool else "听什么") in str(e.payload) for e in events)


@pytest.mark.parametrize("failure", ["immediate", "during_stream", "tool_signal", "unexpected_tool"])
@pytest.mark.parametrize("resume", [False, True])
def test_conversation_only_protocol_failure_speaks_a_local_clarification(failure, resume):
    calls = []

    def stream(**kwargs):
        calls.append(kwargs)
        if failure == "immediate":
            raise LlmProtocolLeakError(provider_id="deepseek", protocol="structured_tool_call")

        def chunks():
            yield ForegroundModelStreamChunk(
                kind="text_delta",
                text="已设置" if resume else "已设置提醒，这句话不应先于工具校验发给用户。" * 3,
            )
            if failure == "during_stream":
                raise LlmProtocolLeakError(provider_id="deepseek", protocol="dsml")
            if failure == "tool_signal":
                yield ForegroundModelStreamChunk(kind="tool_call_started")
            else:
                yield ForegroundModelStreamChunk(
                    kind="tool_calls", tool_calls=[_tool_call("forbidden", "create_timed_reminder")]
                )

        return chunks()

    client = SimpleNamespace(stream_message=stream)
    agent = _build_agent(client)
    agent._prompt_builder = PromptBuilder()
    agent._handle_tool_calls = lambda **_: pytest.fail("不得执行被拒绝的操作")
    context = {"speech_resume": {"topic": "故事"}} if resume else {"short_reply_only": True}
    events = list(
        agent.stream_user_text(
            "接着说" if resume else "听一下",
            now=7,
            interaction_session_id="session",
            character_card=CHARACTER_CARD,
            user_call_name="用户",
            user_self_intro="",
            user_extra_notes="",
            foreground_context=context,
        )
    )
    assert len(calls) == 1 and not calls[0]["tools"] and calls[0]["intent"].tool_mode == "forbid"
    assert all("已设置" not in str(e.payload) and "forbidden" not in str(e.payload) for e in events)
    assert events[-1].type == "assistant.text_final" and not events[-1].payload.get("notice_delivery_failed")
    assert ("讲到哪儿" if resume else "再说") in events[-1].payload["text"]
    assert any(e.type == "assistant.text_chunk" for e in events)


@pytest.mark.parametrize("response", ["blocked", "complete", "empty"])
def test_cancelling_a_buffered_short_reply_does_not_publish_late_speech(response):
    cancelled = Event()

    def stream(**kwargs):
        assert kwargs["cancellation_event"] is cancelled
        if response != "empty":
            yield ForegroundModelStreamChunk(kind="text_delta", text="刚才提到的听取请求")
        cancelled.set()
        if response == "blocked":
            raise LlmProtocolLeakError(provider_id="deepseek", protocol="structured_tool_call")

    agent = _build_agent(SimpleNamespace(stream_message=stream))
    agent._prompt_builder = PromptBuilder()
    events = list(
        agent.stream_user_text(
            "听一下",
            now=7,
            interaction_session_id="session",
            character_card=CHARACTER_CARD,
            user_call_name="用户",
            user_self_intro="",
            user_extra_notes="",
            cancellation_event=cancelled,
            foreground_context={"short_reply_only": True},
        )
    )
    assert not any(e.payload.get("text") or e.payload.get("notice_delivery_failed") for e in events)


@pytest.mark.parametrize(
    "early,cue,retain",
    [("嗯。", "nasal_pair", False), ("嗯。", None, True), ("等一", "nasal_pair", True)],
)
async def test_repeated_filler_after_ack_requires_prior_ack_and_pitch_evidence(early, cue, retain):
    s = VoiceSession()
    await s.frames(22)
    s.partial(early)
    text = "啊！哎，啊！哎。"
    await finish(s, text, cue)
    assert s.requests == ([text] if retain else [])
    assert len(s.cancellations) == int(retain)
