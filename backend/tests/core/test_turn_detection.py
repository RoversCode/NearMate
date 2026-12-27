"""实时轮次模型切换。测试使用假分类器，默认不下载权重。"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from companion.audio.voxturn import assets
from companion.audio.voxturn.service import TurnDetection
from companion.core.api.routers import turn_detection
from companion.realtime.asr_scheduler import EndpointEouResult
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.tests.core.test_realtime_voice_overlap import VoiceSession


class SteppedVoiceSession(VoiceSession):
    """虚拟时间测试在帧间让后台的假模型运行，真实慢模型另设同步屏障测试。"""

    async def frames(self, count, *, speech=True):
        for _ in range(count):
            await super().frames(1, speech=speech)
            pending = self.worker._pending_turn
            if pending is not None:
                await asyncio.wait_for(asyncio.wrap_future(pending.job), 1)


class Engine:
    def __init__(self, score=0.21):
        self.score = score
        self.calls = 0
        self.closed = Event()
        self.alive = True

    def predict(self, pcm16):
        assert not self.closed.is_set()
        self.calls += 1
        if isinstance(self.score, Exception):
            raise self.score
        return self.score

    def close(self):
        self.closed.set()


def until(check, seconds=3):
    limit = time.perf_counter() + seconds
    while not check():
        if time.perf_counter() > limit:
            pytest.fail("轮次判断状态未按期更新")
        time.sleep(0.004)


@pytest.fixture
def setup(tmp_path):
    models, loads = [], []

    def load(path, *, download, progress, cancelled):
        loads.append(download)
        models.append(Engine())
        return models[-1]

    service = TurnDetection(tmp_path, supported=True, load=load)
    service.start()
    yield service, models, loads
    service.close()


def enable(service):
    service.select("voxturn", download=True)
    until(lambda: service.status()["active"] == "voxturn")


def test_smart_default_no_download_and_restarts_with_verified_assets_only(setup, tmp_path):
    service, models, loads = setup
    assert service.status()["active"] == "smart_turn"
    assert service.acquire() is None and not loads and not list(tmp_path.iterdir())
    enable(service)
    assert loads == [True]
    assert service.status()["selected"] == "voxturn"
    service.select("voxturn", download=True)
    assert loads == [True]
    service.close()
    assert models[0].closed.wait(1)
    calls = []

    def restart(path, **kwargs):
        calls.append(kwargs["download"])
        return Engine()

    other = TurnDetection(tmp_path, supported=True, load=restart)
    try:
        other.start()
        until(lambda: other.status()["active"] == "voxturn")
        assert calls == [False]
        other.select("smart_turn")
        assert other.status()["active"] == "smart_turn"
    finally:
        other.close()
    new = TurnDetection(tmp_path, supported=True, load=restart)
    try:
        new.start()
        assert new.acquire() is None and calls == [False]
    finally:
        new.close()


def test_selecting_smart_during_load_prevents_late_publish(tmp_path):
    loading, finish = Event(), Event()
    stale = Engine()

    def load(path, *, download, progress, cancelled):
        progress("正在校验")
        loading.set()
        finish.wait(2)
        assert cancelled()
        return stale

    service = TurnDetection(tmp_path, supported=True, load=load)
    try:
        service.select("voxturn", download=True)
        assert loading.wait(1)
        assert service.status()["phase"] == "preparing"
        assert service.acquire() is None
        service.select("smart_turn")
        finish.set()
        assert stale.closed.wait(1)
        assert service.status()["active"] == "smart_turn"
        assert service.status()["phase"] == "ready"
    finally:
        finish.set()
        service.close()


def test_active_lease_survives_toggle_until_next_utterance(setup):
    service, models, _ = setup
    enable(service)
    current = service.acquire()
    service.select("smart_turn")
    assert service.acquire() is None
    assert not models[0].closed.is_set()
    decision = current.decide_turn_end(bytes(4096))
    assert decision.probability == 0.21 and decision.is_turn_finished
    current.close()
    current.close()
    assert models[0].closed.wait(1)


@pytest.mark.parametrize("response", [TimeoutError("private path"), EOFError(), float("nan"), -1.0, 1.001])
def test_failed_classifier_is_retired_immediately_and_retry_works(setup, response):
    service, models, _ = setup
    enable(service)
    current = service.acquire()
    models[0].score = response
    assert current.decide_turn_end(bytes(400)) is None
    assert service.status()["phase"] == "error" and service.status()["active"] == "smart_turn"
    assert "private" not in str(service.status())
    assert service.acquire() is None
    current.close()
    enable(service)
    assert len(models) == 2 and models[0].closed.is_set()


def test_offline_failure_does_not_persist_an_unusable_first_choice(tmp_path):
    def fail(*args, **kwargs):
        raise RuntimeError("secret debugging payload")

    service = TurnDetection(tmp_path, supported=True, load=fail)
    try:
        service.select("voxturn", download=True)
        until(lambda: service.status()["phase"] == "error")
        assert "secret" not in str(service.status())
        assert service.acquire() is None
    finally:
        service.close()
    restored = TurnDetection(tmp_path, supported=True, load=fail)
    try:
        restored.start()
        assert restored.status()["selected"] == "smart_turn"
    finally:
        restored.close()


def test_api_only_accepts_a_pinned_model_and_keeps_internal_paths_private(setup):
    service, _, _ = setup
    app = FastAPI()
    app.include_router(turn_detection.router)
    app.state.container = SimpleNamespace(
        realtime_input_runtime_owner=SimpleNamespace(turn_detection=service)
    )
    with TestClient(app) as client:
        url = "/api/settings/turn-detection"
        first = client.get(url)
        assert first.headers["Cache-Control"] == "no-store"
        assert first.json()["active"] == "smart_turn"
        assert 1600 <= first.json()["size_mb"] <= 1630
        for body in [
            {"model": "url"},
            {"model": "voxturn", "url": "invalid"},
            {"model": "voxturn", "download": "true"},
            {"model": "smart_turn", "download": True},
        ]:
            assert client.post(url, json=body).status_code in (400, 422)
        assert client.post(url, json={"model": "voxturn", "download": True}).is_success
        until(lambda: client.get(url).json()["active"] == "voxturn")
        assert client.post(url, json={"model": "smart_turn"}).json()["active"] == "smart_turn"


def test_unsupported_machine_stays_on_smart(tmp_path):
    service = TurnDetection(tmp_path, supported=False)
    try:
        service.start()
        assert service.status()["supported"] is False
        with pytest.raises(ValueError):
            service.select("voxturn", download=True)
        assert service.acquire() is None
        assert not list(tmp_path.iterdir())
    finally:
        service.close()


async def test_worker_captures_one_detector_and_uses_its_own_threshold(setup):
    service, models, _ = setup
    s = SteppedVoiceSession(playing=False, finished=False)
    s.runtime.turn_detection = service
    enable(service)
    await s.frames(26)
    service.select("smart_turn")
    await s.frames(14, speech=False)
    # .21 是 VoxTurn 的句尾，不能按 Smart Turn 的 0.7 判，也不能额外套用 160ms。
    assert models[0].calls == 1 and len(s.finals) == 1 and not s.endpoints
    s.worker._reset_input_buffers(reason="track_switched")
    assert models[0].closed.wait(1)
    await s.frames(28)
    await s.frames(7, speech=False)
    assert len(s.endpoints) == 1 and models[0].calls == 1


async def test_switching_to_vox_does_not_take_over_the_current_smart_turn(setup):
    service, models, _ = setup
    s = SteppedVoiceSession(playing=False, finished=True)
    s.runtime.turn_detection = service
    await s.frames(24)
    enable(service)
    await s.finish("原来的句子")
    assert s.requests == ["原来的句子"] and models[0].calls == 0


async def test_vox_gray_area_uses_one_second_rescue_and_no_smart_recheck(setup):
    service, models, _ = setup
    enable(service)
    models[0].score = 0.11
    s = SteppedVoiceSession(playing=False)
    s.runtime.turn_detection = service
    await s.frames(28)
    # 七帧达到初判时间，第八帧收取结果，32 ms 同时计入静音兜底。
    await s.frames(8, speech=False)
    fields = s.endpoints.pop()
    fields.pop("pcm16")
    result = EndpointEouResult(**fields, text="测试句尾", eou_probability=0.4)
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [result]
    s.worker._drain_endpoint_eou_results()
    await s.frames(30, speech=False)
    assert not s.finals and not s.requests
    await s.frames(1, speech=False)
    assert len(s.finals) == 1 and models[0].calls == 1


async def test_worker_uses_smart_on_same_pcm_if_vox_fails(setup):
    service, models, _ = setup
    enable(service)
    samples = []

    def down(pcm):
        samples.append(pcm)
        raise RuntimeError("backend")

    models[0].predict = down
    s = SteppedVoiceSession(playing=False)
    original = s.worker.smart_turn_provider.decide_turn_end

    def fallback(pcm):
        samples.append(pcm)
        return original(pcm)

    s.worker.smart_turn_provider.decide_turn_end = fallback
    s.runtime.turn_detection = service
    await s.frames(30)
    await s.finish("改成下周一")
    assert s.requests == ["改成下周一"] and len(samples) == 2 and samples[0] == samples[1]
    assert service.status()["active"] == "smart_turn"


@pytest.fixture
def isolated_vox_assets(tmp_path):
    """真实进程可能生成加速缓存，不能在调用人的模型目录内测试发布或修复。"""
    import shutil

    from companion.audio.voxturn.weights import FILENAME

    source = Path(os.environ["NEARMATE_VOX_TEST"]).resolve(strict=True)
    assets.verify(source)
    folder = tmp_path.resolve() / "voxturn-v1"
    folder.mkdir()
    for name in ("q", "vox"):
        shutil.copytree(source / name, folder / name)
    cache = source / FILENAME
    if cache.is_file() and not cache.is_symlink():
        shutil.copyfile(cache, folder / FILENAME)
    return folder


@pytest.mark.skipif(not os.getenv("NEARMATE_VOX_TEST"), reason="optional local VoxTurn assets")
def test_real_isolated_process_matches_direct_metal_and_preserves_order(isolated_vox_assets):
    import mlx.core as mx
    from companion.audio.voxturn.metal import MetalTurn
    from companion.audio.voxturn.process import VoxProcess

    root = isolated_vox_assets
    previous = mx.set_cache_limit(64 * 1024 * 1024)
    try:
        ref = MetalTurn(root)
        rng = np.random.default_rng(923)
        cases = []
        for size in (4800, 194400, 128000, 4112):
            pcm = rng.integers(-1024, 1024, size=size, dtype=np.int16)
            keep = pcm[-128000:]
            cases.append((pcm.tobytes(), ref.predict(np.pad(keep, (128000 - len(keep), 0)))))
        del ref
    finally:
        mx.clear_cache()
        mx.set_cache_limit(previous)
    # 不同时驻留两份完整模型，避免在小内存机器上人为挤压语音进程。
    fast = VoxProcess(root, cancelled=lambda: False)
    try:
        for pcm, expected in cases:
            assert fast.predict(pcm) == pytest.approx(expected, abs=0.003)
    finally:
        fast.close()


async def test_last_decision_only_contains_model_and_elapsed_time(setup):
    service, _, _ = setup
    assert service.status()["last_decision"] is None
    s = SteppedVoiceSession(playing=False)
    s.runtime.turn_detection = service
    await s.frames(25)
    await s.finish("对话内容不进入设置")
    assert service.status()["last_decision"] == {"model": "smart_turn", "elapsed_ms": 0.0}
    enable(service)
    await s.frames(25)
    await s.finish("第二句")
    last = service.status()["last_decision"]
    assert set(last) == {"model", "elapsed_ms"}
    assert last["model"] == "voxturn" and last["elapsed_ms"] >= 0
    assert "第二句" not in str(service.status())


def test_owner_shares_selector_with_the_input_runtime(setup):
    from companion.core.realtime_input_runtime_owner import RealtimeInputRuntimeOwner

    service, _, _ = setup
    s = SteppedVoiceSession(playing=False)
    owner = RealtimeInputRuntimeOwner(
        settings=SimpleNamespace(), hub=SimpleNamespace(), runtime=s.runtime, turn_detection=service
    )
    assert owner.runtime.turn_detection is service
    assert owner.turn_detection is service


def test_network_install_sources_are_fixed_and_verified(tmp_path, monkeypatch):
    fetched = []

    def download(sources, target, size, digest, **kwargs):
        assert all(url.startswith("https://") and "/main/" not in url for url in sources)
        assert len(digest) == 64
        fetched.append((target.relative_to(tmp_path).as_posix(), size))

    monkeypatch.setattr(assets, "download_fixed_asset", download)
    assets.download(tmp_path, lambda _: None, lambda: False)
    assert len(fetched) == 4 and sum(n for _, n in fetched) == 1623685368
    assert not assets.present(tmp_path)
    with pytest.raises(ValueError):
        assets.verify(tmp_path)


@pytest.mark.skipif(not os.getenv("NEARMATE_VOX_TEST"), reason="optional local VoxTurn assets")
def test_real_delayed_response_cannot_contaminate_the_next_sentence_or_disable_future_turns(
    isolated_vox_assets, monkeypatch
):
    from companion.audio.voxturn import process
    from companion.audio.voxturn import service as detection

    monkeypatch.setattr(process, "_TIMEOUT", 2.0)
    monkeypatch.setattr(detection, "_RETRY_DELAY", 0.25)
    monkeypatch.setattr(assets, "download", lambda *a: pytest.fail("恢复时不应联网"))
    service = TurnDetection(isolated_vox_assets.parent, supported=True)
    first = np.random.default_rng(31).integers(-32222, 32222, size=58000, dtype=np.int16).tobytes()
    second = bytes(32000)
    try:
        service.select("voxturn", download=False)
        until(lambda: service.status()["active"] == "voxturn", seconds=50)
        engine = service._engine
        late = engine.predict(first)
        expected = engine.predict(second)
        assert abs(late - expected) > 0.00015
        turn = service.acquire()
        with monkeypatch.context() as patch:
            patch.setattr(process, "_TIMEOUT", 0.0001)
            assert turn.decide_turn_end(first) is None
        turn.close()
        until(lambda: service.status()["phase"] != "preparing")
        assert service.status()["active"] == "voxturn"
        following = service.acquire()
        assert following.decide_turn_end(second).probability == pytest.approx(expected, abs=0.0001)
        following.close()
        engine._process.terminate()
        engine._process.join(2)
        status = service.status()
        assert status["active"] == "smart_turn" and status["phase"] == "error"
        until(lambda: service.status()["active"] == "voxturn", seconds=52)
        assert service._engine is not engine
        recovered = service.acquire()
        assert recovered.decide_turn_end(second).probability == pytest.approx(expected, abs=0.0001)
        recovered.close()
    finally:
        service.close()


def test_corrupted_cache_of_correct_size_prompts_explicit_repair(tmp_path, monkeypatch):
    from companion.audio.voxturn.assets import InvalidAssets

    attempts = []
    monkeypatch.setattr(assets, "present", lambda _: True)

    def broken(path, *, download, **kwargs):
        attempts.append(download)
        if not download:
            raise InvalidAssets("private/file")
        return Engine()

    service = TurnDetection(tmp_path, supported=True, load=broken)
    try:
        service.select("voxturn")
        until(lambda: service.status()["phase"] == "error")
        state = service.status()
        assert "private" not in str(state) and "校验" in state["message"]
        assert state["cached"] is False
        assert attempts == [False]
        enable(service)
        assert service.status()["cached"] is True
        assert attempts == [False, True]
    finally:
        service.close()


async def test_runtime_reconfiguration_keeps_the_selection_until_application_exit(setup, monkeypatch):
    from unittest.mock import AsyncMock

    from companion.core.application.lifecycle import ApplicationLifecycle
    from companion.core.realtime_input_runtime_owner import RealtimeInputRuntimeOwner

    service, models, _ = setup
    owner = RealtimeInputRuntimeOwner(
        settings=SimpleNamespace(), hub=SimpleNamespace(), runtime=None, turn_detection=service
    )
    life = ApplicationLifecycle(
        hub=owner.hub,
        realtime_input_runtime_owner=owner,
        assistant_process_supervisor=None,
        livekit_session_service=None,
        background_agent_usage_service=None,
        runtime_event_service=None,
        timed_reminder_delivery=None,
        timed_reminder_scheduler=None,
    )
    monkeypatch.setattr(life, "startup", AsyncMock())
    monkeypatch.setattr(life, "shutdown", AsyncMock())
    async with life(None):
        enable(service)
        owner.shutdown()
        assert service.status()["active"] == "voxturn"
        service.select("smart_turn")
        enable(service)
        assert len(models) == 2
    assert models[-1].closed.wait(1)
    with pytest.raises(RuntimeError):
        service.select("voxturn")


def test_only_vox_worker_reserves_a_small_working_set_when_supported():
    from companion.audio.voxturn.process import _configure_metal

    cache, wired = [], []
    gpu = SimpleNamespace(set_cache_limit=cache.append, set_wired_limit=wired.append)
    for gib, cap in ((8, 6), (16, 1), (16, 12)):
        gpu.device_info = lambda gib=gib, cap=cap: {
            "memory_size": gib * 2**30,
            "max_recommended_working_set_size": cap * 2**30,
        }
        _configure_metal(gpu)
    assert cache == [64 * 2**20] * 3
    assert wired == [1280 * 2**20]

    def unavailable(_):
        raise RuntimeError("Residency unavailable")

    gpu.set_wired_limit = unavailable
    _configure_metal(gpu)


@pytest.mark.parametrize("cancel", [False, True])
def test_no_response_after_the_deadline_cannot_take_over_a_new_selection(setup, cancel):
    from companion.audio.voxturn.process import DelayedReply

    service, models, _ = setup
    enable(service)
    waiting = Event()
    proceed = Event()

    def no_response():
        waiting.set()
        proceed.wait(1)
        if not cancel:
            raise TimeoutError()

    models[0].discard_delayed = no_response
    models[0].score = DelayedReply()
    lease = service.acquire()
    assert lease.decide_turn_end(bytes(500)) is None
    assert waiting.wait(1)
    lease.close()
    assert service.status()["active"] == "smart_turn"
    assert service.acquire() is None
    if cancel:
        service.select("smart_turn")
    proceed.set()
    assert models[0].closed.wait(1)
    assert service.status()["active"] == "smart_turn"
    assert service.status()["phase"] == ("ready" if cancel else "error")


@pytest.mark.parametrize("resumed", [False, True])
async def test_model_wait_never_blocks_microphone_or_reuses_an_earlier_pause(setup, resumed):
    service, models, _ = setup
    enable(service)
    s = VoiceSession(playing=False)
    s.runtime.turn_detection = service
    started, proceed, done = Event(), Event(), Event()
    seen = []

    def slow(pcm):
        started.set()
        seen.append(pcm)
        proceed.wait(0.6)
        done.set()
        return 0.95

    models[0].predict = slow
    try:
        await s.frames(22)
        await s.frames(7, speech=False)
        assert started.wait(0.4)
        await s.frames(6, speech=False)
        assert not done.is_set(), "语音输入线程被慢推理卡住"
        assert not s.finals and not s.endpoints
        if resumed:
            await s.frames(12)
        proceed.set()
        assert done.wait(0.4)
        service._jobs.submit(lambda: None).result(1)
        if resumed:
            await s.frames(5, speech=False)
            assert not s.finals and service.status()["last_decision"] is None
            await s.frames(2, speech=False)
            service._jobs.submit(lambda: None).result(1)
            await s.frames(7, speech=False)
            assert len(seen) == 2 and len(seen[1]) - len(seen[0]) == (6 + 12 + 7) * s.worker.vad_window_bytes
        else:
            # 推理期间的静音已经算进补说时间，不能再从头计时。
            await s.frames(1, speech=False)
            assert len(seen) == 1
        assert len(s.finals) == 1 and not s.endpoints
        assert service.status()["last_decision"]["model"] == "voxturn"
    finally:
        proceed.set()
        s.worker.release_turn_detector()


def test_busy_gpu_can_finish_after_one_quarter_second_without_an_unbounded_wait():
    """播报与识别并行时可能超过 250 ms。收音已独立运行，不必提早丢弃这个结果。"""
    import struct
    from threading import Lock

    from companion.audio.voxturn.process import DelayedReply, VoxProcess

    engine = object.__new__(VoxProcess)
    engine._closed = engine._late = False
    engine._lock = Lock()
    engine._process = SimpleNamespace(is_alive=lambda: True)
    engine._frame = np.zeros(128000, dtype=np.int16)
    engine._channel = SimpleNamespace(
        send_bytes=lambda _: None,
        poll=lambda deadline: deadline >= arrival,
        recv_bytes=lambda _: struct.pack("!d", 0.375),
    )
    arrival = 0.32
    assert engine.predict(b"\x10\x01" * 1024) == 0.375
    arrival = 0.55
    with pytest.raises(DelayedReply):
        engine.predict(b"\x10\x01" * 1024)
    assert not engine._frame.any()


@pytest.mark.parametrize("continue_speaking", [False, True])
async def test_two_consistent_literal_transcripts_keep_time_to_continue_without_a_long_stall(
    setup, continue_speaking
):
    service, models, _ = setup
    enable(service)
    models[0].score = 0.011
    s = SteppedVoiceSession()
    s.runtime.turn_detection = service
    await s.frames(28)
    s.partial("听一下。")
    assert len(s.cancellations) == 1
    await s.frames(8, speech=False)
    fields = s.endpoints.pop()
    fields.pop("pcm16")
    result = EndpointEouResult(**fields, text="听一下。", eou_probability=0.2156, acoustic_cue="level_ting")
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [result]
    s.worker._drain_endpoint_eou_results()
    await s.frames(30, speech=False)
    assert not s.requests and not s.finals
    if continue_speaking:
        models[0].score = 0.95
        await s.frames(24)
        s.partial("听一下这段录音。")
        await s.finish("听一下这段录音。")
        assert s.requests == ["听一下这段录音。"]
    else:
        await s.frames(1, speech=False)
        assert s.requests == ["听一下。"]
        assert not s.finals
    assert len(s.cancellations) == 1


@pytest.mark.parametrize(
    "playing,partial,endpoint,eou",
    [
        (False, "听一下", "听一下。", 0.21),
        (True, "听一下", "听一下。", 0.02),
        (True, "听一下", "听一下这段", 0.21),
        (True, "我想", "我想", 0.21),
        (True, "永恒", "听一下。", 0.21),
    ],
)
async def test_unclear_continuations_keep_the_original_vox_wait(setup, playing, partial, endpoint, eou):
    service, models, _ = setup
    enable(service)
    models[0].score = 0.01
    s = SteppedVoiceSession(playing=playing)
    s.runtime.turn_detection = service
    await s.frames(28)
    s.partial(partial)
    await s.frames(8, speech=False)
    fields = s.endpoints.pop()
    fields.pop("pcm16")
    result = EndpointEouResult(**fields, text=endpoint, eou_probability=eou)
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [result]
    s.worker._drain_endpoint_eou_results()
    await s.frames(45, speech=False)
    assert not s.finals and not s.requests
    s.worker.release_turn_detector()


@pytest.mark.parametrize("score", [0.65, TimeoutError("GPU busy")])
async def test_literal_overlap_keeps_the_whole_sentence_even_if_vox_finishes_or_falls_back(setup, score):
    service, models, _ = setup
    enable(service)
    models[0].score = score
    s = SteppedVoiceSession()
    s.runtime.turn_detection = service
    await s.frames(27)
    s.partial("听一下。")
    await s.frames(29, speech=False)
    assert not s.finals and not s.requests
    await s.frames(27)
    s.partial("听一下这段录音。")
    await s.finish("听一下这段录音。")
    assert s.requests == ["听一下这段录音。"] and len(s.cancellations) == 1


@pytest.mark.parametrize(
    "playing,text,eou,expected",
    [
        (True, "你听一下。", 0.03, True),
        (True, "请听一下。", 0.04, True),
        (True, "不要停，继续说。", 0.21, True),
        (True, "我还没想好……", 0.22, False),
        (True, "我想...", 0.01, False),
        (True, "我想", 0.03, False),
        (False, "你听一下。", 0.03, False),
    ],
)
async def test_stopped_playout_and_independent_sentence_boundary_limit_long_waits(
    setup, playing, text, eou, expected
):
    service, models, _ = setup
    enable(service)
    models[0].score = 0.013
    s = SteppedVoiceSession(playing=playing)
    s.runtime.turn_detection = service
    await s.frames(30)
    s.partial(text[:-2])
    await s.frames(8, speech=False)
    fields = s.endpoints.pop()
    fields.pop("pcm16")
    result = EndpointEouResult(**fields, text=text, eou_probability=eou)
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [result]
    s.worker._drain_endpoint_eou_results()
    await s.frames(59, speech=False)
    assert not s.finals and not s.requests
    await s.frames(5, speech=False)
    assert s.requests == ([text] if expected else [])
    s.worker.release_turn_detector()


def test_result_later_than_two_seconds_can_be_drained_without_blocking_the_sentence(monkeypatch):
    """真实回环曾在 2.59 秒才返回。用虚拟时间检查前台与后台使用不同预算。"""
    import struct
    from threading import Lock

    from companion.audio.voxturn import process

    clock = [0.0]
    replies = [(2.59, 0.9), (2.64, 0.01)]

    def poll(timeout):
        clock[0] = min(clock[0] + timeout, replies[0][0])
        return clock[0] >= replies[0][0]

    monkeypatch.setattr(process, "perf_counter", lambda: clock[0])
    engine = object.__new__(process.VoxProcess)
    engine._closed = engine._late = False
    engine._lock = Lock()
    engine._cancelled = lambda: False
    engine._process = SimpleNamespace(is_alive=lambda: True)
    engine._frame = np.zeros(128000, dtype=np.int16)
    engine._channel = SimpleNamespace(
        send_bytes=lambda _: None,
        poll=poll,
        recv_bytes=lambda _: struct.pack("!d", replies.pop(0)[1]),
    )
    with pytest.raises(process.DelayedReply):
        engine.predict(bytes(4096))
    assert clock[0] == pytest.approx(0.4)
    engine.discard_delayed()
    assert engine.predict(bytes(2048)) == pytest.approx(0.01)
    assert not replies


def test_new_pause_does_not_wait_behind_a_superseded_inference(setup):
    service, models, _ = setup
    enable(service)
    entered, resume = Event(), Event()

    def predict(pcm):
        entered.set()
        resume.wait(2)
        return 0.99

    models[0].predict = predict
    lease = service.acquire()
    try:
        old = lease.submit(bytes(32000))
        assert entered.wait(1) and not old.cancel()
        newer = lease.submit(bytes(48000))
        assert newer.done() and newer.result()[0] is None, "新停顿应立即交给备用模型"
        resume.set()
        assert old.result(1)[0].is_turn_finished
        assert lease.submit(bytes(64000)).result(1)[0].is_turn_finished
    finally:
        resume.set()
        lease.close()


def test_unresponsive_worker_reloads_once_from_cache_without_opening_settings(setup, monkeypatch):
    from companion.audio.voxturn import service as detection
    from companion.audio.voxturn.process import DelayedReply

    monkeypatch.setattr(detection, "_RETRY_DELAY", 0.04, raising=False)
    service, models, loads = setup
    enable(service)
    models[0].score = DelayedReply()
    models[0].discard_delayed = lambda: (_ for _ in ()).throw(TimeoutError("private"))
    first = service.acquire()
    assert first.submit(bytes(2048)).result(1)[0] is None
    first.close()
    assert models[0].closed.wait(1)
    until(lambda: len(models) == 2, seconds=1)
    until(lambda: service.status()["active"] == "voxturn")
    assert loads == [True, False]
    models[1].score = EOFError()
    second = service.acquire()
    assert second.decide_turn_end(bytes(2048)) is None
    second.close()
    assert models[1].closed.wait(1)
    assert service.status()["phase"] == "error"
    assert "自动" not in service.status()["message"]
    enable(service)
    assert len(models) == 3


@pytest.mark.parametrize("action", ["select_smart", "manual_retry", "shutdown"])
def test_retry_cannot_resurrect_a_retired_selection(setup, monkeypatch, action):
    from companion.audio.voxturn import service as detection

    callbacks = []

    class DeferredTimer:
        def __init__(self, delay, callback):
            self.callback = callback
        def start(self):
            callbacks.append(self.callback)
        def cancel(self):
            pass  # 模拟取消与计时器唤醒同时发生。

    monkeypatch.setattr(detection, "Timer", DeferredTimer, raising=False)
    service, models, loads = setup
    enable(service)
    models[0].alive = False
    assert service.status()["active"] == "smart_turn"
    assert len(callbacks) == 1
    if action == "select_smart":
        service.select("smart_turn")
    elif action == "manual_retry":
        enable(service)
    else:
        service.close()
    callbacks[0]()
    if action != "shutdown":
        service._jobs.submit(lambda: None).result(1)
    assert loads == ([True, True] if action == "manual_retry" else [True])
    assert models[0].closed.wait(1)


def test_malformed_score_does_not_start_a_reload_loop(setup, monkeypatch):
    from companion.audio.voxturn import service as detection

    monkeypatch.setattr(detection, "Timer", lambda *a, **kw: pytest.fail("无效输出不能触发自动重载"), raising=False)
    service, models, _ = setup
    enable(service)
    models[0].score = float("nan")
    lease = service.acquire()
    assert lease.decide_turn_end(bytes(1024)) is None
    lease.close()
    assert "无效" in service.status()["message"]


async def test_fallback_timing_explains_the_wait_and_clears_on_next_sentence(setup):
    service, models, _ = setup
    enable(service)
    models[0].score = EOFError("private")
    s = SteppedVoiceSession(playing=False)
    s.runtime.turn_detection = service
    await s.frames(26)
    await s.finish("明早九点")
    status = service.status()
    assert status["last_decision"]["model"] == "smart_turn"
    assert 0 <= status["last_vox_wait_ms"] <= status["last_decision"]["elapsed_ms"]
    service.select("smart_turn")
    await s.frames(26)
    await s.finish("明天见")
    assert service.status()["last_vox_wait_ms"] is None


@pytest.mark.parametrize("playing", [False, True])
async def test_only_cold_speech_without_playout_can_request_one_background_hint(setup, monkeypatch, playing):
    from threading import current_thread

    from companion.audio.voxturn import service as detection

    clock = [100.0]
    monkeypatch.setattr(detection, "perf_counter", lambda: clock[0])
    service, models, _ = setup
    enable(service)
    hints = []
    models[0].prefetch = lambda: hints.append(current_thread())
    s = SteppedVoiceSession(playing=playing)
    s.runtime.turn_detection = service
    await s.frames(24, speech=False)
    assert not hints
    clock[0] += 25
    await s.frames(32)
    service._jobs.submit(lambda: None).result(1)
    assert len(hints) == (0 if playing else 1)
    assert current_thread() not in hints
    await s.finish("帮我读一下")
    await s.frames(20)
    service._jobs.submit(lambda: None).result(1)
    assert len(hints) == (0 if playing else 1)
    s.worker.release_turn_detector()


def test_async_vox_submission_freezes_only_the_eight_second_tail(setup):
    service, models, _ = setup
    enable(service)
    seen = []
    models[0].predict = lambda pcm: seen.append(pcm) or 0.8
    turn = service.acquire()
    pcm = bytearray(b"\x01" * 2048 + b"\x02" * (8 * 32000))
    result = turn.submit(pcm)
    pcm[-1] = 0
    assert result.result(1)[0].is_turn_finished
    turn.close()
    assert len(seen[0]) == 8 * 32000 and isinstance(seen[0], bytes)
    assert seen[0] == b"\x02" * (8 * 32000)


@pytest.mark.parametrize("resume", ["automatic", "manual", "switch"])
def test_only_repeated_double_misses_can_pause_vox_and_pause_never_reloads(setup, monkeypatch, resume):
    from companion.audio.voxturn import service as detection

    service, models, loads = setup
    now = [100.0]
    monkeypatch.setattr(detection, "perf_counter", lambda: now[0])
    enable(service)
    engine = models[0]
    service.record_unavailable(402.0)
    assert service.status()["active"] == "voxturn"
    service.record(vox=False, elapsed_ms=431.0, vox_wait_ms=401.0)
    service.record_unavailable(402.0)
    assert service.status()["active"] == "voxturn"
    now[0] += 120
    service.record_unavailable(400.0)
    assert service.status()["active"] == "voxturn"
    now[0] += 2
    service.record_unavailable(405.0)
    state = service.status()
    assert state["phase"] == "paused"
    assert state["active"] == "smart_turn" and state["selected"] == "voxturn"
    assert service.prefer_cpu_backup
    assert service.acquire(anticipate=True) is None
    service.record(vox=False, elapsed_ms=23.0)
    assert service.status()["phase"] == "paused"
    assert not engine.closed.is_set() and service._retry is None
    if resume == "switch":
        service.select("smart_turn")
        now[0] += 60
        until(engine.closed.is_set)
        assert service.acquire() is None and service.status()["selected"] == "smart_turn"
    else:
        if resume == "manual":
            service.select("voxturn")
        else:
            now[0] += 31
        assert not service.prefer_cpu_backup and service.status()["phase"] == "ready"
        lease = service.acquire()
        assert lease.decide_turn_end(b"12").is_turn_finished
        lease.close()
        assert engine.calls == 1 and not engine.closed.is_set()
    assert models == [engine] and loads == [True]


def test_smart_only_failures_and_busy_skips_never_trigger_a_pressure_pause(setup):
    service, _, _ = setup
    enable(service)
    for wait in [None, None, 0.0, 0.0, 409.0, None, 408.0]:
        service.record_unavailable(wait)
        assert service.status()["phase"] == "ready"
