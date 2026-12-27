"""播报期间的语音输入。真实输入状态机和请求交接，识别结果按场景回放。"""

from __future__ import annotations

from queue import Queue
from types import SimpleNamespace

import pytest
from companion.config.realtime_audio import load_realtime_audio_config
from companion.core.application.assistant_request_models import (
    AssistantRequestContextSnapshot,
)
from companion.realtime.asr_scheduler import (
    EndpointEouResult,
    FinalAsrResult,
    PartialAsrResult,
)
from companion.realtime.assistant_events import CancelCurrentGenerationCommand
from companion.realtime.notify_queue import NotifyQueue
from companion.realtime.realtime_input_runtime import RealtimeInputRuntime
from companion.realtime.realtime_input_worker import RealtimeInputWorker


class VoiceSession:
    """让音频帧、识别结果和播报切换按可复现的顺序到达。"""

    def __init__(self, *, playing=True, speaker=None, finished=True):
        config = load_realtime_audio_config()
        vad = SimpleNamespace(is_speech_frame=any, reset=lambda: None)
        smart_turn = SimpleNamespace(
            decide_turn_end=lambda _: SimpleNamespace(
                is_turn_finished=finished, probability=0.97 if finished else 0.3
            )
        )
        self.runtime = RealtimeInputRuntime(
            wakeword_provider=object(),
            vad_provider=vad,
            asr_provider=object(),
            smart_turn_provider=smart_turn,
            realtime_audio_config=config,
        )
        self.runtime.bind_runtime_identity(
            input_runtime_id="input-runtime-00000000-0000-4000-8000-000000000001", input_runtime_epoch=1
        )
        self.runtime.current_audio_session_id = "voice"
        self.controls = []
        self.requests = []
        self.resolved = []
        self.events = Queue()
        self.partials = []
        self.finals = []
        self.endpoints = []
        self.now = 1.0
        scheduler = SimpleNamespace(
            submit_partial=lambda **kw: self.partials.append(kw) or True,
            submit_final=lambda **kw: self.finals.append(kw) or True,
            submit_endpoint_eou=lambda **kw: self.endpoints.append(kw) or True,
            reset=lambda: None,
        )
        prepared = SimpleNamespace(
            snapshot=AssistantRequestContextSnapshot(
                character_card=None,
                user_call_name="用户",
                user_self_intro="",
                user_extra_notes="",
                turn_material_context_id=None,
                environment_snapshot=None,
                foreground_context={},
            ),
            commit_enqueued=lambda: True,
            rollback=lambda: True,
        )
        self.worker = RealtimeInputWorker(
            realtime_input_runtime=self.runtime,
            vad_provider=vad,
            smart_turn_provider=smart_turn,
            realtime_audio_config=config,
            audio_queue=NotifyQueue(),
            control_queue=NotifyQueue(),
            event_queue=self.events,
            asr_scheduler=scheduler,
            now=lambda: self.now,
            speaker_verification_provider=speaker,
            assistant_request_submitter=lambda req: self.requests.append(req.user_text) or True,
            assistant_control_submitter=lambda cmd: self.controls.append(cmd) or True,
            assistant_request_context_preparer=SimpleNamespace(
                prepare_final_asr_request_context=lambda **_: prepared
            ),
            voice_turn_resolved_handler=self._resolve,
        )
        if playing:
            self.play("A")

    def play(self, name):
        self.runtime.interaction_state.register_assistant_request(self.now, request_id=name)
        self.runtime.apply_assistant_audio_publishing_started(
            now=self.now, request_id=name, generation_id="gen-" + name
        )

    def _resolve(self, turn_id, request_id, dispatch=None):
        self.resolved.append((turn_id, request_id))
        if dispatch:
            assert dispatch()

    @property
    def cancellations(self):
        return [c for c in self.controls if isinstance(c, CancelCurrentGenerationCommand)]

    async def frames(self, count, *, speech=True):
        for _ in range(count):
            self.now += 0.032
            pcm = bytes([int(speech)]) * self.worker.vad_window_bytes
            await self.worker._process_vad_window(pcm, duration_ms=32.0)

    def partial(self, text):
        fields = self.partials[-1].copy()
        fields.pop("pcm16")
        self.worker.asr_scheduler.drain_completed = lambda: [PartialAsrResult(text=text, **fields)]
        self.worker._drain_partial_asr_results()

    async def finish(self, text):
        await self.frames(14, speech=False)
        if self.endpoints:
            fields = self.endpoints.pop().copy()
            fields.pop("pcm16")
            self.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [
                EndpointEouResult(text=text, eou_probability=0.99, **fields)
            ]
            self.worker._drain_endpoint_eou_results()
            await self.frames(7, speech=False)
        if self.finals:
            fields = self.finals.pop().copy()
            fields.pop("pcm16")
            self.worker.asr_scheduler.drain_completed_final = lambda: [FinalAsrResult(text=text, **fields)]
            self.worker._drain_final_asr_results()


@pytest.mark.parametrize("text", ["嗯嗯。", "嗯，嗯", "嗯哼", "Mm-hmm.", "uh huh"])
async def test_backchannel_keeps_speaking_and_closes_input_without_a_chat_message(text):
    s = VoiceSession()
    await s.frames(20)
    s.partial(text)
    assert not s.cancellations
    await s.finish(text)
    assert not s.cancellations and not s.requests
    assert s.runtime.interaction_state.turn_state == "speaking"
    assert len(s.resolved) == 1 and s.resolved[0][1] is None
    assert not any(e.type == "user.final_transcript" for e in s.events.queue)


@pytest.mark.parametrize("text", ["停！", "停停停。", "停一下", "等一下。", "先别说了", "STOP!", "Wait."])
async def test_stop_cancels_only_the_overlapping_reply_once_and_never_dispatches(text):
    s = VoiceSession()
    await s.frames(20)
    s.partial(text)
    assert len(s.cancellations) == 1
    await s.finish(text)
    assert len(s.cancellations) == 1
    cancel = s.cancellations[0]
    assert (cancel.request_id, cancel.generation_id, cancel.reason) == ("A", "gen-A", "barge_in")
    assert not s.requests
    assert [e.type for e in s.events.queue].count("barge_in.detected") == 1
    assert len(s.resolved) == 1 and s.resolved[0][1] is None


@pytest.mark.parametrize("finished", [True, False])
@pytest.mark.parametrize("text, stops", [("停。", 1), ("嗯嗯", 0), ("Stop!", 1), ("允许发送", 0)])
async def test_short_overlap_is_only_allowed_to_stop_playout(finished, text, stops):
    s = VoiceSession(finished=finished)
    await s.frames(10)  # 320 ms，有效开口，未达到普通 600 ms 门槛。
    await s.finish(text)
    assert len(s.cancellations) == stops
    assert not s.requests
    assert len(s.resolved) == 1 and s.resolved[0][1] is None
    assert not any(e.type == "user.final_transcript" for e in s.events.queue)


@pytest.mark.parametrize(
    "text", ["嗯嗯，不对，改成七点", "停，改到明天", "停车场在哪", "取消刚才的任务", "我同意这次操作"]
)
async def test_a_correction_or_command_after_a_partial_is_delivered_verbatim(text):
    s = VoiceSession()
    await s.frames(20)
    s.partial("嗯嗯")
    assert not s.cancellations
    await s.frames(16)
    s.partial(text)
    assert len(s.cancellations) == 1
    await s.finish(text)
    assert len(s.cancellations) == 1 and s.requests == [text]


async def test_stop_partial_does_not_consume_a_longer_final_request():
    s = VoiceSession()
    await s.frames(20)
    s.partial("停")
    assert len(s.cancellations) == 1
    await s.finish("停，别发邮件，改成保存草稿。")
    assert s.requests == ["停，别发邮件，改成保存草稿。"]
    assert len(s.cancellations) == 1


@pytest.mark.parametrize("text", ["停一下", "嗯嗯"])
async def test_late_final_cannot_stop_the_next_reply_or_generate_a_followup(text):
    s = VoiceSession()
    await s.frames(20)
    s.play("B")
    await s.finish(text)
    assert not s.cancellations and not s.requests
    assert s.runtime.interaction_state.current_assistant_output_identity() == ("B", "gen-B")


@pytest.mark.parametrize("text, expected", [("嗯嗯", ["嗯嗯"]), ("停", []), ("停一下", ["停一下"])])
async def test_without_playback_the_original_transcript_filter_still_applies(text, expected):
    s = VoiceSession(playing=False)
    await s.frames(20)
    await s.finish(text)
    assert not s.cancellations and s.requests == expected


@pytest.mark.parametrize("nframes", [10, 20])
async def test_no_bypass_of_speaker_verification(nframes):
    s = VoiceSession(speaker=SimpleNamespace(verify=lambda _: SimpleNamespace(best_similarity=0.08)))
    await s.frames(nframes)
    if s.partials:
        s.partial("停")
    await s.finish("停")
    assert not s.cancellations and not s.requests
    assert s.resolved[0][1] is None


async def test_playout_is_captured_at_voice_onset_before_vad_confirmation():
    s = VoiceSession()
    await s.frames(4)
    s.play("B")
    await s.frames(16)
    s.partial("停一下")
    await s.finish("停一下")
    assert not s.cancellations and not s.requests


async def test_a_pending_turn_does_not_target_another_reply_at_promotion():
    s = VoiceSession()
    await s.frames(20)
    await s.frames(14, speech=False)
    assert s.finals
    await s.frames(10)
    s.play("B")
    await s.finish("嗯嗯")
    await s.finish("停")
    assert not s.cancellations and not s.requests
    assert len(s.resolved) == 2


async def test_backchannel_final_from_cached_endpoint_does_not_interrupt():
    s = VoiceSession(finished=False)
    await s.frames(20)
    await s.finish("哦，嗯，哦，嗯。")
    assert not s.cancellations and not s.requests
    assert s.runtime.interaction_state.turn_state == "speaking"


@pytest.mark.parametrize("text", ["嗯，嗯", "啊哈。", "uh-huh"])
async def test_listener_response_does_not_clear_the_avatar_caption(text):
    s = VoiceSession()
    await s.frames(20)
    s.partial(text)
    await s.finish(text)
    assert not s.cancellations and not s.requests
    assert not any(e.type.startswith("user.") for e in s.events.queue)


async def test_short_stop_can_interrupt_before_final_grace_and_still_take_a_correction():
    s = VoiceSession()
    await s.frames(10)
    await s.frames(2, speech=False)
    assert len(s.partials) == 1
    s.partial("停！")
    assert len(s.cancellations) == 1
    assert not s.requests
    await s.frames(8, speech=False)
    assert len(s.partials) == 1
    await s.frames(20)
    await s.finish("停，改成八点。")
    assert s.requests == ["停，改成八点。"]
    assert len(s.cancellations) == 1


async def test_a_short_noise_probe_cannot_trigger_an_ordinary_command_or_displace_subtitles():
    s = VoiceSession()
    await s.frames(9)
    await s.frames(3, speech=False)
    assert len(s.partials) == 1
    s.partial("同意发送")
    assert not s.cancellations
    assert not any(e.type.startswith("user.") for e in s.events.queue)
    await s.finish("我同意")
    assert not s.requests and not s.cancellations


@pytest.mark.parametrize("playing", [True, False])
async def test_short_audio_does_not_trigger_extra_recognition_outside_eligible_overlap(playing):
    s = VoiceSession(playing=playing, speaker=object() if playing else None)
    await s.frames(10)
    await s.finish("停！")
    assert not s.partials and not s.requests and not s.cancellations


async def test_late_partial_cannot_reopen_an_absorbed_backchannel():
    s = VoiceSession()
    await s.frames(20)
    await s.finish("嗯嗯。")
    s.partial("停一下")
    assert not s.cancellations
    assert not any(e.type.startswith("user.") for e in s.events.queue)


@pytest.mark.parametrize("text, stops", [("嗯嗯。", 0), ("等一下！", 1)])
async def test_local_interjections_close_after_grace_even_with_low_endpoint_confidence(text, stops):
    s = VoiceSession(finished=False)
    await s.frames(20)
    await s.frames(7, speech=False)
    snapshot = s.endpoints.pop()
    snapshot.pop("pcm16")
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [
        EndpointEouResult(text=text, eou_probability=0.01, **snapshot)
    ]
    s.worker._drain_endpoint_eou_results()
    await s.frames(7, speech=False)
    assert len(s.resolved) == 1
    assert len(s.cancellations) == stops and not s.requests


async def test_rejected_cancellation_is_not_announced_and_can_retry_on_final():
    s = VoiceSession()
    await s.frames(20)
    submit = s.worker.assistant_control_submitter
    s.worker.assistant_control_submitter = lambda _: False
    s.partial("停")
    assert not any(e.type == "barge_in.detected" for e in s.events.queue)
    s.worker.assistant_control_submitter = submit
    await s.finish("停")
    assert len(s.cancellations) == 1
    assert [e.type for e in s.events.queue].count("barge_in.detected") == 1


async def test_stop_waits_for_verified_speaker_then_interrupts_once():
    s = VoiceSession(speaker=SimpleNamespace(verify=lambda _: SimpleNamespace(best_similarity=0.65)))
    await s.frames(16)
    s.partial("停")
    assert not s.cancellations
    await s.frames(4)
    assert len(s.cancellations) == 1
    await s.finish("停")
    assert len(s.cancellations) == 1 and not s.requests


async def test_protected_reply_routes_to_episode_instead_of_cancelling():
    from companion.foreground_self_reflection.models import InputDiversionResult

    s = VoiceSession()
    s.worker.input_diversion_port = SimpleNamespace(
        is_attention_active=lambda **_: True,
        divert_final_input=lambda _: InputDiversionResult(
            status="accepted",
            reason="input_diverted_to_episode",
            episode_id="episode-1",
            history_disposition="unattended_episode",
        ),
    )
    await s.frames(20)
    s.partial("停")
    await s.finish("停")
    assert not s.cancellations and not s.requests
    finals = [e for e in s.events.queue if e.type == "user.final_transcript"]
    assert len(finals) == 1 and finals[0].payload["episode_id"] == "episode-1"


@pytest.mark.parametrize(
    "text", ["请停一下。", "先停", "停下来", "请你先别说了", "停一停。", "please stop", "Wait a second."]
)
async def test_polite_playout_control_does_not_start_another_reply(text):
    s = VoiceSession()
    await s.frames(25)
    await s.finish(text)
    assert len(s.cancellations) == 1 and not s.requests


@pytest.mark.parametrize(
    "text",
    [
        "请听一下。",
        "听一下这段录音",
        "听一下",
        "停一下，我要改时间。",
        "嗯哼，继续。",
        "停一下这个任务",
        "Stop the task.",
        "Don't stop.",
    ],
)
async def test_similar_sounding_requests_and_qualifiers_stay_intact(text):
    s = VoiceSession()
    await s.frames(25)
    await s.finish(text)
    assert len(s.cancellations) == 1
    assert s.requests == [text]


async def test_generation_assigned_after_onset_can_still_stop_the_same_request():
    s = VoiceSession(playing=False)
    s.runtime.interaction_state.register_assistant_request(s.now, request_id="A")
    s.runtime.apply_assistant_audio_publishing_started(now=s.now, request_id="A", generation_id=None)
    await s.frames(10)
    s.runtime.apply_assistant_audio_publishing_started(now=s.now, request_id="A", generation_id="gen-A")
    await s.finish("停。")
    assert [(c.request_id, c.generation_id) for c in s.cancellations] == [("A", "gen-A")]


async def test_a_backchannel_revision_revokes_an_unconfirmed_interrupt():
    s = VoiceSession(speaker=SimpleNamespace(verify=lambda _: SimpleNamespace(best_similarity=0.65)))
    await s.frames(16)
    s.partial("听听")
    assert not s.cancellations
    await s.frames(2)
    # 模拟调度间隔设得更短，声纹放行前同一轮中间结果已被纠正。
    s.worker._submit_partial_asr_snapshot(submitted_at=s.now, submitted_at_ms=s.now * 1000)
    s.partial("嗯嗯")
    await s.frames(2)
    await s.finish("嗯嗯")
    assert not s.cancellations and not s.requests


async def test_queued_cancellation_clears_only_the_interrupted_request():
    from companion.realtime.assistant_process_bridge import AssistantProcessBridge

    s = VoiceSession()
    await s.frames(20)
    s.partial("停")
    await s.finish("停")
    s.play("B")
    queued = Queue()
    queued.put(s.cancellations[0])
    cleared, forwarded = [], []
    bridge = AssistantProcessBridge(
        assistant_runtime=SimpleNamespace(submit_control_command=forwarded.append),
        assistant_request_queue=Queue(),
        assistant_control_queue=queued,
        event_queue=s.events,
        audio_output_scheduler=SimpleNamespace(
            clear_pending_audio=lambda: pytest.fail("不应清空其他回复的音频"),
            clear_pending_audio_for_request=cleared.append,
        ),
    )
    assert bridge.bridge_assistant_control_commands_once()
    assert cleared == ["A"]
    assert forwarded == s.cancellations


@pytest.mark.parametrize("partial,final", [
    ("原来如。", "原来如此。"), ("哦，原来是", "哦，原来是这样。"), ("哈哈", "哈哈哈！"),
    ("嗯，对对", "嗯，对对对。"), ("我在听", "我在听。"), ("这样", "这样啊。"),
    ("好有道", "好有道理。"), ("嗯，原来如", "嗯，原来如此。"), ("哇", "哇，好厉害！"),
])
async def test_learned_reactions_can_span_partial_and_final_without_taking_the_floor(partial, final):
    s = VoiceSession()
    await s.frames(20)
    s.partial(partial)
    assert not s.cancellations
    await s.frames(10)
    await s.finish(final)
    assert not s.requests and not s.cancellations
    assert len(s.resolved) == 1
    assert s.runtime.interaction_state.turn_state == "speaking"


@pytest.mark.parametrize("text", [
    "好的，打开微信。", "嗯，等一下", "原来是这样吗？", "我在听音乐。", "我在听你说。",
    "哇这是什么？", "嗯，不对，先别发", "我说我明白了", "这样好不好？", "确认", "允许", "好的",
    "对的", "可以", "同意", "没错", "是的", "好了", "继续播放", "我也喜欢猫", "给我听一下",
    "哈哈，换个话题吧", "我在听，改成明天。", "对了", "我记得是这样", "好有道理吗", "好厉害？",
])
async def test_reaction_model_keeps_business_answers_questions_and_corrections(text):
    s = VoiceSession()
    await s.frames(25)
    s.partial(text)
    await s.finish(text)
    assert s.requests == [text] and len(s.cancellations) == 1


async def test_reaction_partial_followed_by_real_request_becomes_actionable():
    s = VoiceSession()
    await s.frames(20)
    s.partial("哦，原来是这样。")
    assert not s.cancellations
    await s.frames(18)
    s.partial("哦，原来是这样，不过你算错了。")
    assert len(s.cancellations) == 1
    await s.finish("哦，原来是这样，不过你算错了。")
    assert s.requests == ["哦，原来是这样，不过你算错了。"]


async def test_new_reaction_classifier_is_not_used_for_ordinary_input_or_pending_actions():
    s = VoiceSession(playing=False)
    await s.frames(23)
    await s.finish("原来如此。")
    assert s.requests == ["原来如此。"]
    s = VoiceSession()
    await s.frames(23)
    s.worker._turn_voice_target = "pending"
    assert s.worker._classify_interjection("对对对", None) is None
    assert s.worker._classify_interjection("停", None) == "stop_playout"

@pytest.mark.parametrize("text", ["好", "对", "我", "停一下吧台的音乐。", "嗯听一下", "听一下", "你说"])
async def test_overlap_model_does_not_classify_acknowledgement_or_other_single_characters(text):
    s = VoiceSession()
    await s.frames(22)
    assert s.worker._classify_interjection(text, None) is None
