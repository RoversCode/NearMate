"""用受控的输入和线程屏障检查语音调度，不依赖麦克风或在线服务。"""

from __future__ import annotations

import asyncio
import time
from queue import Queue
from threading import Event, current_thread
from types import SimpleNamespace

import pytest
from companion.audio.pcm16_utils import (
    REQUIRED_SPEAKER_VERIFICATION_SPEECH_CHUNK_COUNT,
    SPEAKER_VERIFICATION_CHUNK_BYTES,
)
from companion.audio.providers.base import PartialTranscript
from companion.config.realtime_audio import load_realtime_audio_config
from companion.realtime.asr_scheduler import AsrScheduler
from companion.realtime.audio_runtime_thread import AudioRuntimeThread
from companion.realtime.realtime_input_worker import RealtimeInputWorker

from backend.tests.core.test_realtime_voice_overlap import VoiceSession


def snapshot(count=1024, turn="turn-1"):
    return {
        "pcm16": bytes(count),
        "turn_id": turn,
        "input_track_generation": 1,
        "byte_count": count,
        "submitted_at": time.monotonic(),
    }


def until(check):
    deadline = time.monotonic() + 2.0
    while not check():
        if time.monotonic() >= deadline:
            pytest.fail("语音调度未完成")
        time.sleep(0.003)


def test_asr_thread_reuses_loop_and_executor_and_releases_both_on_stop():
    loops = []
    threads = []

    async def recognize(pcm):
        loops.append(asyncio.get_running_loop())
        threads.append(await asyncio.to_thread(current_thread))
        return "完成"

    async def partial(pcm):
        return PartialTranscript(text=await recognize(pcm))

    scheduler = AsrScheduler(
        asr_provider=SimpleNamespace(transcribe_partial=partial, transcribe_final=recognize),
        text_eou_provider=SimpleNamespace(predict_end_probability=lambda _: 0.9),
    )
    scheduler.start()
    try:
        assert scheduler.submit_partial(**snapshot())
        until(lambda: scheduler.completed_count)
        assert scheduler.submit_endpoint_eou(**snapshot(2048))
        until(lambda: scheduler.completed_endpoint_eou_count)
        assert scheduler.submit_final(**snapshot(3072))
        until(lambda: scheduler.completed_final_count)
        assert len(loops) == 3 and len(set(loops)) == len(set(threads)) == 1
    finally:
        scheduler.stop()
    assert all(loop.is_closed() for loop in loops)
    assert all(not thread.is_alive() for thread in threads)


def test_audio_thread_sleeps_until_signalled_and_wakes_on_asr_errors_and_stop():
    async def recognize(_pcm):
        raise RuntimeError("local test")

    delivered = Queue()
    turns = Queue()
    worker = RealtimeInputWorker(
        realtime_input_runtime=SimpleNamespace(asr_provider=SimpleNamespace(transcribe_partial=recognize)),
        vad_provider=None,
        smart_turn_provider=None,
        realtime_audio_config=load_realtime_audio_config(),
        audio_queue=Queue(),
        control_queue=Queue(),
        event_queue=delivered,
        assistant_request_submitter=None,
        assistant_control_submitter=None,
        assistant_output_enabled=False,
        now=time.monotonic,
    )
    once = worker.process_once

    async def process():
        await once()
        turns.put(1)

    worker.process_once = process
    thread = AudioRuntimeThread(worker=worker)
    worker.asr_scheduler.start()
    try:
        thread.start()
        worker.notify_work_available()
        turns.get(timeout=1)
        time.sleep(0.12)
        assert turns.empty(), "空队列不应每 20 ms 轮询一次"
        assert worker.asr_scheduler.submit_partial(**snapshot())
        assert delivered.get(timeout=1).type == "runtime.internal_error"
    finally:
        thread.stop(timeout=1)
        worker.asr_scheduler.stop()
    assert not thread.is_running and thread.last_error is None


async def test_long_utterance_keeps_only_speaker_window_and_immutable_snapshots():
    session = VoiceSession(playing=False)
    worker = session.worker
    await session.frames(25)
    first = session.partials[0]["pcm16"]
    await session.frames(150)
    max_bytes = REQUIRED_SPEAKER_VERIFICATION_SPEECH_CHUNK_COUNT * SPEAKER_VERIFICATION_CHUNK_BYTES
    assert len(worker._current_turn_speaker_pcm16) == max_bytes
    assert isinstance(first, bytes)
    assert first == b"\x01" * session.partials[0]["byte_count"]
    await session.frames(15, speech=False)
    final = session.finals[0]["pcm16"]
    assert isinstance(final, bytes)
    assert final.startswith(b"\x01" * (worker.vad_window_bytes * 175))
    assert len(final) == session.finals[0]["byte_count"] == worker._finalizing_byte_count
    assert not worker._current_turn_pcm16, "已交给最终识别的整句不应保留第二份可写副本"
    await session.frames(160)
    assert len(worker._pending_next_turn_speaker_pcm16) == max_bytes
    assert len(worker._pending_next_turn_pcm16) == 160 * worker.vad_window_bytes
    assert final == session.finals[0]["pcm16"]


def test_partial_retains_configured_suffix_and_original_version_but_final_keeps_every_sample():
    seen = []

    async def partial(pcm):
        seen.append(pcm)
        return PartialTranscript(text="嗯")

    async def final(pcm):
        seen.append(pcm)
        return "完成"

    limit = 12 * 32000
    provider = SimpleNamespace(transcribe_partial=partial, transcribe_final=final, partial_window_bytes=limit)
    scheduler = AsrScheduler(asr_provider=provider)
    scheduler.start()
    data = snapshot(limit + 1024)
    pcm = b"\x01" * 1024 + b"\x02" * limit
    data["pcm16"] = bytearray(pcm)
    try:
        assert scheduler.submit_partial(**data)
        data["pcm16"][0:] = bytes(len(pcm))
        until(lambda: scheduler.completed_count)
        result = scheduler.drain_completed()[0]
        assert result.byte_count == len(pcm) and result.acoustic_cue is None
        data["pcm16"] = pcm
        assert scheduler.submit_final(**data)
        until(lambda: scheduler.completed_final_count)
        assert seen == [pcm[-limit:], pcm]
    finally:
        scheduler.stop()


@pytest.mark.parametrize("route", ["primary", "fallback", "recheck"])
async def test_smart_turn_never_blocks_input_or_applies_a_superseded_pause(route, tmp_path):
    from companion.audio.providers.smart_turn_provider import (
        RealSmartTurnProvider,
        SmartTurnProviderConfig,
    )
    from companion.audio.voxturn.service import TurnDetection

    from backend.tests.core.test_adaptive_turn import eou
    from backend.tests.core.test_turn_detection import Engine, enable

    entered, proceed = Event(), Event()
    owner = current_thread()
    threads = []

    def predict(audio):
        assert audio.size == 128000
        threads.append(current_thread())
        if route == "recheck" and len(threads) == 1:
            return 0.24
        entered.set()
        if current_thread() is not owner:
            proceed.wait(2)
        return 0.99

    s = VoiceSession(playing=False)
    provider = RealSmartTurnProvider(
        config=SmartTurnProviderConfig(), predict_turn_finished_probability=predict
    )
    s.worker.smart_turn_provider = provider
    service = None
    try:
        if route == "fallback":
            service = TurnDetection(tmp_path, supported=True, load=lambda *a, **k: Engine(EOFError()))
            enable(service)
            s.runtime.turn_detection = service
        await s.frames(30)
        await s.frames(7, speech=False)
        if route == "fallback":
            service._jobs.submit(lambda: None).result(1)
            await s.frames(1, speech=False)
        if route == "recheck":
            until(lambda: threads)
            for _ in range(20):
                await s.frames(1, speech=False)
                if s.endpoints:
                    break
                await asyncio.sleep(0.001)
            eou(s, 0.52, "旧的停顿")
            await s.frames(19, speech=False)
        assert entered.wait(1)
        assert owner not in threads, "收音线程不能直接运行 Smart Turn 或后台回退"
        await s.frames(8, speech=False)
        assert not s.finals and not s.requests
        await s.frames(20)
        proceed.set()
        await s.frames(6, speech=False)
        assert not s.finals and not s.requests
        await s.frames(1, speech=False)
        until(lambda: s.worker._pending_turn.job.done())
        await s.frames(7, speech=False)
        assert len(s.finals) == 1 and not s.requests
        assert s.finals[0]["pcm16"].count(b"\x01") == 50 * s.worker.vad_window_bytes
    finally:
        proceed.set()
        s.worker.release_turn_detector()
        if service is not None:
            service.close()
        provider.shutdown()
    assert len(set(threads)) == 1 and not threads[0].is_alive()


async def test_livekit_delivers_one_vad_window_per_dispatch_without_losing_samples(
    monkeypatch,
):
    from companion.realtime import livekit_media_session as media

    raw = bytes(range(256)) * 40  # 320 ms / 10 个 VAD 窗口。
    queued = []
    closed = []

    class Stream:
        def __init__(self, track, *, sample_rate, num_channels, frame_size_ms=10, **kwargs):
            self.size = frame_size_ms * sample_rate * num_channels * 2 // 1000

        async def __aiter__(self):
            for start in range(0, len(raw), self.size):
                frame = SimpleNamespace(
                    data=memoryview(raw[start : start + self.size]),
                    sample_rate=16000,
                    num_channels=1,
                )
                yield SimpleNamespace(frame=frame)

        async def aclose(self):
            closed.append(True)

    monkeypatch.setattr(media.rtc, "AudioStream", Stream)
    session = SimpleNamespace(_input_frame_sequence_no=0, _enqueue_audio_item=queued.append)
    await media.LiveKitMediaSession._consume_audio_track(
        session, object(), asyncio.Event(), input_track_generation=3
    )
    assert b"".join(i.pcm16 for i in queued) == raw and closed
    assert [i.duration_ms for i in queued] == [32.0] * 10
    assert [i.input_frame_sequence_no for i in queued] == list(range(1, 11))
    assert all(i.input_track_generation == 3 for i in queued)


@pytest.mark.parametrize("replacement", ["final", "endpoint", "track_reset"])
def test_superseded_partial_yields_after_native_encode_without_decoding_or_reporting_failure(
    replacement,
):
    """即使新请求发生在不可中断的原生编码中，返回后也不再做过期的解码。"""
    import numpy as np
    from companion.audio.qwen_asr_gguf.inference.asr import QwenASREngine
    from companion.audio.qwen_asr_gguf.inference.schema import DecodeResult

    entered, release = Event(), Event()
    decoded = []
    engine = object.__new__(QwenASREngine)

    def encode(samples):
        entered.set()
        assert release.wait(2)
        return np.zeros((5, 2), dtype=np.float32), 0

    def decode(*args, **kwargs):
        decoded.append(True)
        return DecodeResult(text="过期", stable_tokens=[1])

    engine.model = SimpleNamespace(n_embd=2, tokenize=lambda text: [1])
    engine.ID_IM_START = engine.ID_IM_END = engine.ID_AUDIO_START = engine.ID_AUDIO_END = 1
    engine.ID_ASR_TEXT = 2
    engine.embedding_table = np.eye(3, 2, dtype=np.float32)
    engine.encoder = SimpleNamespace(accepts_partial_window=False, encode=encode)
    engine.hotword_radar = engine.aligner = None
    engine.verbose = False
    engine._decode = decode

    async def partial(_):
        result = await asyncio.to_thread(engine.asr, np.ones(8000, dtype=np.float32), "", "Chinese")
        return PartialTranscript(result.text)

    async def final(_):
        return "完整话轮"

    scheduler = AsrScheduler(
        asr_provider=SimpleNamespace(transcribe_partial=partial, transcribe_final=final),
        text_eou_provider=SimpleNamespace(predict_end_probability=lambda _: 0.85),
    )
    scheduler.start()
    try:
        assert scheduler.submit_partial(**snapshot(16000))
        assert entered.wait(1)
        if replacement == "track_reset":
            scheduler.reset()
        if replacement == "endpoint":
            assert scheduler.submit_endpoint_eou(**snapshot(18000))
        else:
            assert scheduler.submit_final(
                **snapshot(18000, "turn-2" if replacement == "track_reset" else "turn-1")
            )
        release.set()
        until(lambda: scheduler.completed_final_count or scheduler.completed_endpoint_eou_count)
        assert not decoded and not scheduler.drain_completed()
        assert not scheduler.drain_errors() and scheduler.last_error is None
        results = scheduler.drain_completed_final() + scheduler.drain_completed_endpoint_eou()
        assert [result.text for result in results] == ["完整话轮"]
    finally:
        release.set()
        scheduler.stop()


async def test_hung_smart_turn_cannot_buffer_silence_indefinitely():
    from concurrent.futures import Future

    session = VoiceSession(playing=False)
    pending = Future()
    session.worker.smart_turn_provider.submit_turn_end = lambda _: pending
    await session.frames(29)
    await session.frames(40, speech=False)
    assert pending.cancelled() and len(session.endpoints) == 1
    assert not session.finals and not session.requests
    await session.frames(24)
    assert session.worker._endpoint_eou_pending_state is None


def test_reset_accepts_final_for_new_track_even_if_old_native_final_is_still_running():
    entered, release = Event(), Event()

    async def final(pcm):
        if len(pcm) == 512:
            entered.set()
            assert release.wait(2)
            return "旧轨道"
        return "新轨道"

    scheduler = AsrScheduler(asr_provider=SimpleNamespace(transcribe_final=final))
    scheduler.start()
    try:
        assert scheduler.submit_final(**snapshot(512))
        assert entered.wait(1)
        assert not scheduler.submit_final(**snapshot(512))
        scheduler.reset()
        new = dict(snapshot(1024, "new"), input_track_generation=2)
        assert scheduler.submit_final(**new)
        assert not scheduler.submit_final(**new)
        release.set()
        until(lambda: scheduler.completed_final_count)
        assert [result.text for result in scheduler.drain_completed_final()] == ["新轨道"]
    finally:
        release.set()
        scheduler.stop()


async def test_continued_speech_releases_stale_text_endpoint_before_new_partial():
    entered, release = Event(), Event()
    eou_calls = []

    async def final(_):
        entered.set()
        assert release.wait(2)
        return "未说完"

    async def partial(_):
        return PartialTranscript(text="继续说")

    s = VoiceSession(playing=False, finished=False)
    await s.frames(24)
    scheduler = AsrScheduler(
        asr_provider=SimpleNamespace(transcribe_final=final, transcribe_partial=partial),
        text_eou_provider=SimpleNamespace(predict_end_probability=lambda text: eou_calls.append(text) or 0.9),
    )
    s.worker.asr_scheduler = scheduler
    scheduler.start()
    try:
        await s.frames(7, speech=False)
        assert entered.wait(1)
        assert not scheduler.submit_partial(**snapshot())
        await s.frames(1)
        assert scheduler.submit_partial(**snapshot())
        release.set()
        until(lambda: scheduler.completed_count)
        assert not scheduler.drain_completed_endpoint_eou() and not eou_calls
        assert [result.text for result in scheduler.drain_completed()] == ["继续说"]
    finally:
        release.set()
        scheduler.stop()


async def test_closed_smart_executor_preserves_text_endpoint_and_microphone():
    s = VoiceSession(playing=False)

    def stopped(_):
        raise RuntimeError("closed")

    s.worker.smart_turn_provider.submit_turn_end = stopped
    await s.frames(24)
    await s.frames(9, speech=False)
    assert len(s.endpoints) == 1
    await s.frames(1)
    assert not s.worker._endpoint_eou_pending_state


async def test_stale_input_bursts_count_every_drop_and_limit_logs(monkeypatch):
    from companion.realtime import realtime_input_worker as module

    s = VoiceSession(playing=False)
    reports = []
    monkeypatch.setattr(
        module,
        "logger",
        SimpleNamespace(
            warning=lambda *args: reports.append(args),
            error=lambda *args: reports.append(args),
        ),
    )
    for count in (24, 1):
        for _ in range(count):
            s.worker.audio_queue.put(
                SimpleNamespace(
                    input_track_generation=s.worker.active_input_track_generation,
                    received_at=s.now - 0.15,
                )
            )
            await s.worker._process_next_audio_item()
        s.now += 1.01
    assert s.worker.dropped_stale_audio_frames == 25
    assert len(reports) == 2 and 25 in reports[-1]


async def test_speech_does_not_requeue_the_startup_ping():
    from companion.realtime.assistant_events import WarmupForegroundCommand

    s = VoiceSession(playing=False)
    await s.frames(26)
    assert not any(isinstance(cmd, WarmupForegroundCommand) for cmd in s.controls)


async def test_native_asr_uses_existing_dedicated_thread_but_never_blocks_a_shared_event_loop():
    from companion.audio.bootstrap.qwen_asr_worker import RealtimeAsrWorker

    calls = []
    worker = RealtimeAsrWorker(config=None, engine=None)
    worker._run_sync = lambda waveform, kind: calls.append(current_thread()) or {"text": "完成"}

    async def recognize(pcm):
        return (await worker.run(pcm, "final"))["text"]

    scheduler = AsrScheduler(asr_provider=SimpleNamespace(transcribe_final=recognize))
    scheduler.start()
    try:
        assert scheduler.submit_final(**snapshot())
        until(lambda: scheduler.completed_final_count)
        assert calls == [scheduler._thread]
        assert await recognize(bytes(512)) == "完成"
        assert len(calls) == 2 and calls[1] not in {calls[0], current_thread()}
    finally:
        scheduler.stop()


async def test_after_vox_stall_use_original_cpu_graph_without_waiting_on_same_gpu(tmp_path, monkeypatch):
    import numpy as np
    from companion.audio.providers.smart_turn_provider import (
        RealSmartTurnProvider,
        SmartTurnProviderConfig,
    )
    from companion.audio.voxturn.service import TurnDetection

    from backend.tests.core.test_turn_detection import Engine, enable

    calls = []
    s = VoiceSession(playing=False)
    smart = RealSmartTurnProvider(
        config=SmartTurnProviderConfig(), predict_turn_finished_probability=lambda _: 0
    )
    smart._predict_turn_finished_probability = None
    smart._apple = SimpleNamespace(
        predict=lambda _: calls.append(("metal", current_thread())) or 0.95,
        close=lambda: None,
    )
    smart._fast_features = SimpleNamespace(extract=lambda _: np.zeros((1, 80, 800), dtype=np.float32))
    cpu = SimpleNamespace(run=lambda *_: calls.append(("cpu", current_thread())) or [np.array([[0.98]])])
    monkeypatch.setattr(smart, "_ensure_onnx_session", lambda: setattr(smart, "_onnx_session", cpu))
    s.worker.smart_turn_provider = smart
    service = TurnDetection(tmp_path, supported=True, load=lambda *a, **k: Engine(EOFError()))
    try:
        enable(service)
        s.runtime.turn_detection = service
        await s.frames(30)
        await s.frames(7, speech=False)
        service._jobs.submit(lambda: None).result(1)
        await s.frames(1, speech=False)
        until(lambda: s.worker._pending_turn.job.done())
        await s.frames(1, speech=False)
        assert calls[0][0] == "cpu" and calls[0][1] is not current_thread()
        assert service.status()["last_decision"]["model"] == "smart_turn"
        assert smart.submit_turn_end(bytes(3200)).result(2)[0].is_turn_finished
        assert calls == [("cpu", calls[0][1]), ("metal", calls[0][1])]
    finally:
        s.worker.release_turn_detector()
        service.close()
        smart.shutdown()


async def test_missing_acoustic_result_forgets_previous_score_even_when_both_models_time_out(
    tmp_path,
):
    from concurrent.futures import Future

    from companion.audio.voxturn.service import TurnDetection

    from backend.tests.core.test_turn_detection import Engine, enable

    service = TurnDetection(tmp_path, supported=True, load=lambda *a, **k: Engine(EOFError()))
    pending = Future()
    s = VoiceSession(playing=False)
    s.worker.smart_turn_provider.submit_turn_end = lambda _: pending
    try:
        enable(service)
        service.record(vox=True, elapsed_ms=22.3)
        s.runtime.turn_detection = service
        await s.frames(30)
        await s.frames(7, speech=False)
        service._jobs.submit(lambda: None).result(1)
        await s.frames(42, speech=False)
        assert pending.cancelled() and len(s.endpoints) == 1
        status = service.status()
        assert status["last_decision"] is None and status["last_unavailable"]
        assert status["last_vox_wait_ms"] is not None
        service.record(vox=False, elapsed_ms=13.5)
        assert not service.status()["last_unavailable"]
        assert service.status()["last_vox_wait_ms"] is None
    finally:
        s.worker.release_turn_detector()
        service.close()


def test_macos_backup_graph_does_not_retain_a_second_work_buffer_pool(monkeypatch, tmp_path):
    import sys

    import onnxruntime as ort
    from companion.audio.bootstrap import smart_turn_runtime as smart
    from streamvox_runtime import ensure_single_onnxruntime_distribution

    ensure_single_onnxruntime_distribution()
    path = tmp_path / "backup.onnx"
    path.touch()
    monkeypatch.setattr(smart.sys, "platform", "darwin")
    monkeypatch.setattr(
        sys.modules["onnxruntime"],
        "InferenceSession",
        lambda *a, **kw: kw["sess_options"],
    )
    options = smart.create_onnx_session(smart.SmartTurnRuntimeConfig(model_path=path))
    assert options.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL
    assert options.intra_op_num_threads == 4
    assert options.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert not options.enable_cpu_mem_arena and not options.enable_mem_pattern


def test_unavailable_backup_does_not_disable_primary_metal(monkeypatch):
    from companion.audio.providers.smart_turn_provider import (
        RealSmartTurnProvider,
        SmartTurnProviderConfig,
    )

    def unavailable():
        raise RuntimeError("not installed")

    smart = RealSmartTurnProvider(
        config=SmartTurnProviderConfig(), predict_turn_finished_probability=lambda _: 0
    )
    smart._predict_turn_finished_probability = None
    smart._apple = SimpleNamespace(predict=lambda _: 0.87, close=lambda: None)
    smart._fast_features = SimpleNamespace(extract=lambda _: None)
    monkeypatch.setattr(smart, "_ensure_onnx_session", unavailable)
    try:
        assert smart.submit_after_vox(bytes(512)).result(2)[0].is_turn_finished
        assert smart._apple is not None
    finally:
        smart.shutdown()


async def test_cpu_choice_is_fixed_for_the_whole_paused_turn_even_after_recovery(tmp_path, monkeypatch):
    from concurrent.futures import Future

    from companion.audio.providers.base import SmartTurnDecision
    from companion.audio.voxturn import service as detection

    from backend.tests.core.test_turn_detection import Engine, enable

    now = [100.0]
    monkeypatch.setattr(detection, "perf_counter", lambda: now[0])
    model = Engine()
    service = detection.TurnDetection(tmp_path, supported=True, load=lambda *_args, **_kw: model)
    s = VoiceSession(playing=False)
    cpu = []

    def on_cpu(audio):
        cpu.append(len(audio))
        future = Future()
        future.set_result((SmartTurnDecision(is_turn_finished=True, probability=0.94), 31.3))
        return future

    def on_gpu(audio):
        pytest.fail("保护期内开口的这一句不再占用 GPU")

    s.worker.smart_turn_provider.submit_after_vox = on_cpu
    s.worker.smart_turn_provider.submit_turn_end = on_gpu
    try:
        enable(service)
        s.runtime.turn_detection = service
        service.record_unavailable(402.0)
        service.record_unavailable(403.0)
        assert service.status()["phase"] == "paused"
        await s.frames(30)
        now[0] += 31
        assert service.status()["active"] == "voxturn"
        await s.frames(19, speech=False)
        assert len(cpu) == 1 and not model.calls
        assert len(s.finals) == 1
        assert service.status()["last_decision"] == {"model": "smart_turn", "elapsed_ms": 31.3}
        assert service.status()["last_vox_wait_ms"] is None
    finally:
        s.worker.release_turn_detector()
        service.close()
