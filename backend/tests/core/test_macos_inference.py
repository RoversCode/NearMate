"""macOS 推理选择、模型存储和实时播放的跨平台合约测试。"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from companion.audio.providers import tts_provider
from companion.config.realtime_audio import load_realtime_audio_config
from companion.core import execution_probe, runtime_paths
from companion.core.execution_config import resolve_user_model_directory


@pytest.mark.parametrize("metal_ready, expected", [(True, "metal"), (False, "cpu")])
def test_macos_probes_only_local_backends(monkeypatch, metal_ready, expected):
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "macos")

    def probe(kind, backend):
        return {"kind": kind, "backend": backend, "available": backend != "metal" or metal_ready}

    monkeypatch.setattr(execution_probe, "probe_backend", probe)
    capabilities = execution_probe.probe_execution_capabilities()
    assert [(v["kind"], v["backend"]) for v in capabilities["backends"]] == [
        ("onnx", "cpu"),
        ("llama", "metal"),
        ("llama", "cpu"),
    ]
    assert capabilities["recommendation"] == {"onnx_provider": "cpu", "llama_backend": expected}


@pytest.mark.parametrize(
    "onnx, llama, expected",
    [
        ("cpu", "cpu", "cpu"),
        ("cpu", "metal", "metal"),
        ("cuda", "cuda", "metal"),
        ("directml", "vulkan", "metal"),
    ],
)
def test_macos_migrates_windows_backends_but_keeps_cpu_choice(monkeypatch, tmp_path, onnx, llama, expected):
    monkeypatch.setattr("platform.machine", lambda: "arm64")
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "macos")
    monkeypatch.setattr(sys, "platform", "darwin")
    path = tmp_path / "execution-config.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "model_directory": str(tmp_path / "Voice Models"),
                "selection": {"onnx_provider": onnx, "llama_backend": llama},
            }
        )
    )
    settings = load_realtime_audio_config(execution_config_path=path)
    assert settings.asr.engine.llm_backend == expected
    assert settings.asr.engine.onnx_provider == ("mlx" if expected == "metal" else "cpu")
    assert settings.smart_turn.provider == ("mlx" if expected == "metal" else "CPUExecutionProvider")
    assert settings.text_eou.provider == settings.vad.provider == "CPUExecutionProvider"
    assert settings.wakeword.num_threads == 1
    assert settings.speaker_verification.num_threads == 2


def test_voice_storage_stays_outside_entire_signed_app(monkeypatch, tmp_path):
    app = tmp_path / "NearMate.app"
    root = app / "Contents" / "Resources"
    root.mkdir(parents=True)
    monkeypatch.setenv("NEARMATE_PACKAGED", "1")
    monkeypatch.setattr(runtime_paths, "RESOURCE_ROOT", root)
    for parent in [root, root.parent, app]:
        with pytest.raises(ValueError, match="安装目录"):
            resolve_user_model_directory(str(parent / "Voice Models"))
    assert resolve_user_model_directory(str(tmp_path / "声音 1")) == (tmp_path / "声音 1").resolve()


@pytest.mark.parametrize(
    "model, first_seconds, should_buffer",
    [
        ("s2-pro-4b-gguf", 1.9, True),
        ("s2-pro-4b-gguf", 0.4, False),
        ("breeze-tts-2-gguf", 1.9, True),
        ("breeze-tts-2-gguf", 0.4, False),
        ("voxcpm2-gguf", 1.9, True),
        ("voxcpm2-gguf", 0.4, False),
        ("qwen3-tts-clone-0.6b-gguf", 1.9, False),
    ],
)
def test_realtime_tts_only_waits_for_a_segment_when_heavy_models_cannot_keep_up(
    monkeypatch, model, first_seconds, should_buffer
):
    monkeypatch.setattr(sys, "platform", "darwin")
    emitted = []
    now = [0.0]

    def stream(*args, **kwargs):
        for i in range(3):
            now[0] += first_seconds
            emitted.append(i)
            yield np.full(44100, (i + 1) * 0.1, dtype=np.float32)

    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=44100), list_voices=lambda: ["role"], stream=stream
    )
    provider = tts_provider.StreamVoxTtsProvider(
        engine=engine, role_name="role", config=tts_provider.StreamVoxProviderConfig(model=model)
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    result = iter(provider.stream_segment("语音连续播放。", "test"))
    first = next(result)
    assert emitted == ([0, 1, 2] if should_buffer else [0])
    frames = [first, *result]
    assert [chunk.is_final for chunk in frames] == [False, False, False, True]
    assert [len(chunk.pcm16) for chunk in frames] == [88200, 88200, 88200, 0]
    assert all(chunk.generation_id == "test" for chunk in frames)
    assert np.all(np.diff([np.frombuffer(c.pcm16, dtype=np.int16)[0] for c in frames[:-1]]) > 0)


def test_slow_s2_interruption_discards_buffered_speech(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    active = [True]
    now = [0.0]

    def stream(*args, **kwargs):
        now[0] = 2.0
        yield np.ones(44100, dtype=np.float32)
        active[0] = False
        yield np.ones(44100, dtype=np.float32)
        pytest.fail("取消后不能继续消耗模型输出")

    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(
            runtime=SimpleNamespace(sample_rate=44100), list_voices=lambda: ["role"], stream=stream
        ),
        role_name="role",
        config=tts_provider.StreamVoxProviderConfig(model="s2-pro-4b-gguf"),
        is_generation_active=lambda _: active[0],
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    assert list(provider.stream_segment("打断", "test")) == []


def test_unbounded_file_transcription_keeps_samples_after_offset(tmp_path):
    """文件入口不指定 duration 时应读到结尾，显式给定的时间窗口仍需精确裁切。"""
    import soundfile as sf
    from companion.audio.qwen_asr_gguf.inference.asr import QwenASREngine

    signal = np.linspace(-0.25, 0.25, 16000, dtype=np.float32)
    path = tmp_path / "输入 1.wav"
    sf.write(path, signal, 16000, subtype="FLOAT")
    engine = QwenASREngine.__new__(QwenASREngine)
    engine.config = SimpleNamespace(chunk_size=12.0, memory_num=1)
    engine.asr = lambda audio, **kwargs: audio
    np.testing.assert_array_equal(engine.transcribe(str(path)), signal)
    np.testing.assert_array_equal(engine.transcribe(str(path), start_second=0.25), signal[4000:])
    np.testing.assert_array_equal(
        engine.transcribe(str(path), start_second=0.25, duration=0.5), signal[4000:12000]
    )


def test_smart_turn_uses_reference_at_decision_boundaries(monkeypatch, tmp_path):
    from companion.audio.providers import smart_turn_provider as smart

    monkeypatch.setattr(sys, "platform", "darwin")
    predictions = iter([0.0, 0.70001, 0.5102, 0.91])
    monkeypatch.setitem(
        sys.modules,
        "companion.audio.apple.smart_turn",
        SimpleNamespace(AppleSmartTurn=lambda _: SimpleNamespace(predict=lambda _: next(predictions))),
    )
    scores = iter([0.69999, 0.5098])

    def load_onnx(config):
        assert config.provider == "CPUExecutionProvider"
        return SimpleNamespace(run=lambda *_: [np.array([[next(scores)]], dtype=np.float32)])

    monkeypatch.setattr(smart, "create_onnx_session", load_onnx)
    provider = smart.RealSmartTurnProvider(
        config=smart.SmartTurnProviderConfig(
            ambiguous_probability=0.51,
            runtime_config=smart.SmartTurnRuntimeConfig(
                model_path=tmp_path / "smart.onnx",
                provider="mlx",
            ),
        )
    )
    assert not provider.decide_turn_end(bytes(320)).is_turn_finished
    assert provider.decide_turn_end(bytes(320)).probability < 0.51
    assert provider.decide_turn_end(bytes(320)).is_turn_finished


@pytest.mark.parametrize("fault", ["unavailable", "load", "run"])
def test_text_turn_acceleration_falls_back_once_without_changing_the_input(monkeypatch, tmp_path, fault):
    from companion.audio.apple import text_eou
    from companion.audio.providers import text_eou_provider as provider

    monkeypatch.setattr(sys, "platform", "darwin")
    config = provider.TextEouProviderConfig(model_dir=str(tmp_path))
    (tmp_path / provider.RealTextEouProvider._LANG_TO_FILE["chinese"]).touch()
    tokenizer = tmp_path / provider.TEXT_EOU_TOKENIZER_RELATIVE_PATH
    tokenizer.parent.mkdir(parents=True, exist_ok=True)
    tokenizer.touch()
    encoded = SimpleNamespace(ids=[12, 34] + [0] * 126, attention_mask=[1, 1] + [0] * 126)
    monkeypatch.setattr(
        provider,
        "Tokenizer",
        SimpleNamespace(
            from_file=lambda _: SimpleNamespace(
                token_to_id=lambda _: 0,
                enable_truncation=lambda **kw: None,
                enable_padding=lambda **kw: None,
                encode=lambda *a, **kw: encoded,
            )
        ),
    )
    loaded = []

    def run_fast(*_):
        loaded.append("run")
        raise RuntimeError("operator unavailable")

    def load(_):
        loaded.append("load")
        if fault == "load":
            raise RuntimeError("extension unavailable")
        return None if fault == "unavailable" else SimpleNamespace(run=run_fast)

    def original(_, inputs):
        assert inputs["input_ids"].tolist() == [encoded.ids]
        assert inputs["attention_mask"].tolist() == [encoded.attention_mask]
        loaded.append("original")
        return [np.array([[0.0, 0.0]])]

    monkeypatch.setattr(text_eou, "create_sme_session", load)
    monkeypatch.setattr(
        provider.RealTextEouProvider, "_reference_session", lambda *_: SimpleNamespace(run=original)
    )
    engine = provider.RealTextEouProvider(config=config)
    assert engine.predict_end_probability("你好") == 0.5
    assert engine.predict_end_probability("你好") == 0.5
    assert not engine.uses_sme
    assert loaded == ["load", *(["run"] if fault == "run" else []), "original", "original"]


@pytest.mark.parametrize("model", ["voxcpm2-gguf", "s2-pro-4b-gguf"])
def test_macos_slow_first_chunk_can_resume_streaming_when_decode_is_fast(monkeypatch, model):
    monkeypatch.setattr(sys, "platform", "darwin")
    produced = []
    clock = [0.0]

    def stream(*args, **kwargs):
        for step, elapsed in enumerate((0.92, 0.09, 0.12, 0.09)):
            produced.append(step)
            clock[0] += elapsed
            yield np.full(2560, (step + 1) * 0.1, np.float32)

    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=16000), list_voices=lambda: ["role"], stream=stream
    )
    provider = tts_provider.StreamVoxTtsProvider(
        engine=engine, role_name="role", config=tts_provider.StreamVoxProviderConfig(model=model)
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    chunks = iter(provider.stream_segment("只在预填充时等待。", "trial"))
    first = next(chunks)
    assert produced == [0, 1]
    second = next(chunks)
    assert produced == [0, 1]
    all_chunks = [first, second, *chunks]
    assert [len(ch.pcm16) for ch in all_chunks] == [5120] * 4 + [0]
    assert [ch.is_final for ch in all_chunks] == [False] * 4 + [True]
    assert np.all(np.diff([np.frombuffer(item.pcm16, dtype=np.int16)[0] for item in all_chunks[:-1]]) > 0)


def test_intel_mac_uses_the_cpu_only_b8683_release(monkeypatch, tmp_path):
    import platform

    from companion.audio.qwen_asr_gguf.inference.llama_backend import (
        build_required_backend_dll_paths,
    )
    from companion.core.runtime_profile import (
        normalize_execution_selection,
        runtime_profile_defaults,
    )

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "macos")
    defaults = runtime_profile_defaults()
    assert defaults.asr_onnx_provider == defaults.llama_backend == "cpu"
    assert normalize_execution_selection("cpu", "metal") == ("cpu", "cpu")
    config = load_realtime_audio_config(execution_config_path=tmp_path / "empty.json")
    assert config.smart_turn.provider == "CPUExecutionProvider"
    assert config.asr.engine.llm_backend == config.asr.engine.onnx_provider == "cpu"
    libs = build_required_backend_dll_paths(tmp_path, use_gpu=False, backend="cpu")
    assert {lib.name for lib in libs} == {
        "libggml-base.dylib",
        "libggml-blas.dylib",
        "libggml-cpu.dylib",
        "libggml-rpc.dylib",
        "libggml.dylib",
        "libllama.dylib",
    }


@pytest.mark.parametrize("backend, expected", [("cpu", 2), ("metal", 1)])
def test_qwen_cpu_waits_for_one_extra_chunk_before_playback(monkeypatch, backend, expected):
    """首包包含的可播放波形最少，慢速 CPU 需要多攒一块来覆盖第三块的生成时间。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    produced = []

    def stream(*args, **kwargs):
        for index, (elapsed, samples) in enumerate(((0.62, 5760), (0.39, 7680), (0.44, 11520))):
            clock[0] += elapsed
            produced.append(index)
            yield np.full(samples, 0.1, np.float32)

    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=24000), list_voices=lambda: ["role"], stream=stream
    )
    provider = tts_provider.StreamVoxTtsProvider(
        engine=engine,
        role_name="role",
        config=tts_provider.StreamVoxProviderConfig(
            model="qwen3-tts-clone-1.7b-gguf", llama_backend=backend
        ),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    chunks = iter(provider.stream_segment("音频连续性测试", "trial"))
    first = next(chunks)
    assert len(produced) == expected
    assert [len(c.pcm16) for c in [first, *chunks]] == [11520, 15360, 23040, 0]


def test_existing_apple_voice_preloads_prompt_before_first_sentence(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    prepared = []
    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=44100),
        list_voices=lambda: ["test"],
        preload_voice=prepared.append,
    )
    tts_provider.StreamVoxTtsProvider(
        engine=engine,
        role_name="test",
        config=tts_provider.StreamVoxProviderConfig(model="s2-pro-4b-gguf"),
    )
    assert prepared == ["test"]


@pytest.mark.parametrize(
    "first_rtf, next_rtf, expected",
    [
        (0.85, 0.9, 1),
        (1.15, 0.73, 2),
        (1.06, 1.03, 3),
    ],
)
def test_apple_stream_adapts_start_to_generation_speed(monkeypatch, first_rtf, next_rtf, expected):
    """高负载时借用一小段音频，恢复速度后不应把整句压到最后再交付。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    now = [0.0]
    emitted = []
    runtime = SimpleNamespace(sample_rate=44100)
    sample = 2048 / runtime.sample_rate

    def stream(*args, **kwargs):
        for i in range(17):
            count = 6 if i == 0 else 4
            now[0] += count * sample * (first_rtf if i == 0 else next_rtf) + (0.055 if i == 0 else 0)
            emitted.append(i)
            yield np.full(2048 * count, (i + 1) * 0.01, np.float32)

    metrics = SimpleNamespace(first_chunk_ms=50 + first_rtf * (6 * 2048 / 44100 * 1000), prefill_ms=50)
    engine = SimpleNamespace(runtime=runtime, last_telemetry=metrics, actual_backends={"mlx": ["vocoder"]}, list_voices=lambda: ["role"], stream=stream)
    provider = tts_provider.StreamVoxTtsProvider(
        engine=engine,
        role_name="role",
        config=tts_provider.StreamVoxProviderConfig(model="s2-pro-4b-gguf"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    chunks = iter(provider.stream_segment("我想听你讲一个关于海边的故事。", "t"))
    first = next(chunks)
    assert len(emitted) == expected
    started = now[0]
    duration = len(first.pcm16) / 2 / runtime.sample_rate
    for chunk in chunks:
        if not chunk.is_final:
            assert now[0] - started <= duration
            duration += len(chunk.pcm16) / 2 / runtime.sample_rate
    assert duration == pytest.approx(70 * sample)


def test_breeze_busy_second_packet_does_not_cause_a_gap(monkeypatch):
    """复测在前缀结束后 GPU 变慢时捕获的 160 ms 包时序。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    now = [0.0]
    steps = [0.243] + [0.171] * 10 + [0.136] * 16

    def stream(*args, **kwargs):
        for step in steps:
            now[0] += step
            yield np.ones(3840, np.float32)

    runtime = SimpleNamespace(apple_first_rtf=0.81, sample_rate=24000)
    metrics = SimpleNamespace(first_chunk_ms=50 + 0.81 * 160, prefill_ms=50)
    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=runtime, last_telemetry=metrics, actual_backends={"mlx": ["vocoder"]}, list_voices=lambda: ["role"], stream=stream),
        role_name="role",
        config=tts_provider.StreamVoxProviderConfig(model="breeze-tts-2-gguf"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    chunks = iter(provider.stream_segment("你还可以随时叫我停下来。", "turn"))
    first = next(chunks)
    start = now[0]
    assert start < 1
    available = len(first.pcm16) / 48000
    for packet in chunks:
        if packet.is_final:
            continue
        assert now[0] <= start + available
        available += len(packet.pcm16) / 48000
    assert available == pytest.approx(len(steps) * 0.16)


@pytest.mark.parametrize(
    "previous, signal, text, intervals",
    [
        (
            1.14,
            0.986,
            "先检查一下麦克风，然后打开日历。你还可以随时叫我停下来。",
            [0.301, 0.12, 0.1525, 0.246, 0.2591, 0.2159, 0.2259, 0.1949, 0.2051, 0.1947],
        ),
        (
            1.08,
            0.934,
            "山里的风穿过竹林，窗外刚好下起了小雨。",
            [0.287, 0.1199, 0.1511, 0.2128, 0.2009, 0.1935, 0.2029, 0.1938, 0.2081],
        ),
        (
            0.86,
            0.79,
            "如果遇到不熟悉的事情，我会先帮你查清楚，再告诉你结果。",
            [0.227, 0.125, 0.142, 0.17, 0.187, 0.23, 0.215, 0.223, 0.215, 0.218],
        ),
        (
            1.05,
            0.959,
            "山里的风穿过竹林，窗外刚好下起了小雨。",
            [0.290, 0.136, 0.139, 0.199, 0.196, 0.199, 0.218, 0.194, 0.214, 0.198, 0.207,
             0.227, 0.219, 0.208, 0.225, 0.208, 0.211, 0.208, 0.205, 0.199, 0.215, 0.206, 0.197],
        ),
        (
            1.015,
            0.939,
            "如果遇到不熟悉的事情，我会先帮你查清楚，再告诉你结果。",
            [0.280, 0.132, 0.137, 0.194, 0.175, 0.181, 0.202, 0.219, 0.173, 0.179, 0.196,
             0.186, 0.254, 0.208, 0.291, 0.269, 0.249, 0.233, 0.248, 0.278, 0.221, 0.205,
             0.180, 0.178, 0.291, 0.190, 0.176, 0.199, 0.238, 0.220, 0.202],
        ),
        (
            1.13,
            0.872,
            "别担心，我们慢慢来。深呼吸，放轻松。",
            [0.261, 0.119, 0.152, 0.236, 0.259, 0.255, 0.214, 0.214, 0.289, 0.234, 0.234,
             0.215, 0.211, 0.225, 0.222, 0.233, 0.213, 0.208, 0.255, 0.296, 0.209, 0.221,
             0.202, 0.193, 0.178, 0.180, 0.174],
        ),
    ],
)
def test_s2_slowdown_after_first_few_packets(monkeypatch, previous, signal, text, intervals):
    """在连续播放中复现原来第六包起断流的情况。避免单次快速分包掩盖持续降速。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    now = [0.0]

    def stream(*args, **kwargs):
        for i, dt in enumerate([*intervals, *([0.17] * 10)]):
            now[0] += dt
            n = (5, 3, 3)[i] if i < 3 else 4
            yield np.ones(2048 * n, np.float32)

    runtime = SimpleNamespace(
        sample_rate=44100
    )
    metrics = SimpleNamespace(first_chunk_ms=50 + signal * (5 * 2048 / 44100 * 1000), prefill_ms=50)
    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=runtime, last_telemetry=metrics, actual_backends={"mlx": ["vocoder"]}, list_voices=lambda: ["role"], stream=stream),
        role_name="role",
        config=tts_provider.StreamVoxProviderConfig(model="s2-pro-4b-gguf"),
    )
    provider._mac_playout = tts_provider._MacPlayout("previous", 0.0, previous)
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    chunks = iter(provider.stream_segment(text, "t"))
    lead = len(next(chunks).pcm16) / 88200
    start = now[0]
    assert start < 1.6
    for packet in chunks:
        if packet.pcm16:
            assert now[0] - start <= lead
            lead += len(packet.pcm16) / 88200


def test_qwen_cpu_long_sentence_accounts_for_a_slow_first_packet(monkeypatch):
    """慢处理器的四帧包比后续六帧包短，不能由它单独推断整句速度。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    frames = [(0.95, 3), (0.40, 4)] + [(0.51, 6)] * 13

    def stream(*args, **kwargs):
        for dt, n in frames:
            clock[0] += dt
            yield np.full(n * 1920, 0.1, np.float32)

    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(
            runtime=SimpleNamespace(sample_rate=24000), list_voices=lambda: ["r"], stream=stream
        ),
        role_name="r",
        config=tts_provider.StreamVoxProviderConfig(model="qwen3-tts-clone-1.7b-gguf", llama_backend="cpu"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    packets = iter(
        provider.stream_segment("下周一起去植物园吧，沿途还可以听一听风吹过竹林的声音。", "long")
    )
    first = next(packets)
    start = clock[0]
    assert start < 3
    total = len(first.pcm16) / 48000
    for p in packets:
        if p.pcm16:
            assert clock[0] - start <= total
            total += len(p.pcm16) / 48000
    assert total == pytest.approx(6.8)


@pytest.mark.parametrize(
    "model,signal,previous,arrivals,max_start",
    [
        (
            "s2-pro-4b-gguf", 0.86, 0.0,
            [270, 140, 140, 443, 176, 181, 185, 198, 185, 163, 177, 166, 166, 187, 215,
             421, 194, 196, 242, 210, 192, 224, 274, 178, 176, 195, 168, 183, 70],
            1800,
        ),
        (
            "s2-pro-4b-gguf", 0.81, 1.05,
            [250, 130, 130, 163, 175, 161, 159, 195, 177, 193, 177, 177, 164, 180, 187,
             186, 203, 236, 276, 267, 264, 252, 222, 190, 180, 167, 191, 206, 55],
            850,
        ),
        (
            "s2-pro-4b-gguf", 0.82, 0.99,
            [260, 132, 124, 182, 195, 178, 378, 169, 180, 174, 182, 174, 173, 187, 202,
             173, 251, 208, 153, 173, 184, 193, 197, 178, 280, 229, 224, 208, 64],
            850,
        ),
        (
            "breeze-tts-2-gguf", 0.7, 0.0,
            [148, 125, 144, 158, 142, 134, 151, 164, 143, 129, 128, 187, 178, 203,
             231, 218, 163, 126, 118, 125, 127, 133, 137, 136, 136, 128, 126, 82],
            450,
        ),
        (
            "breeze-tts-2-gguf", 0.76, 0.85,
            [285, 120, 120, 116, 112, 115, 117, 117, 113, 115, 114, 109, 110, 114, 137,
             202, 223, 224, 218, 224, 200, 203, 222, 226, 208, 234, 217, 222, 209, 210,
             217, 118, 109, 119, 135, 138],
            750,
        ),
    ],
)
def test_mac_long_speech_handles_temporary_contention(
    monkeypatch, model, signal, previous, arrivals, max_start
):
    """回放 M5 忙碌时实测的长句包间隔。起播前合并的头两包按估计拆开。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    is_s2 = model == "s2-pro-4b-gguf"
    rate = 44100 if is_s2 else 24000
    runtime = SimpleNamespace(
        sample_rate=rate
    )

    def stream(*args, **kwargs):
        for i, delay in enumerate(arrivals):
            clock[0] += delay / 1000
            n = (5, 3, 3)[i] if i < 3 else 4
            samples = n * 2048 if is_s2 else 3840
            if i == len(arrivals) - 1:
                samples = 2048 if is_s2 else 1920
            yield np.full(samples, 0.1, np.float32)

    metrics = SimpleNamespace(first_chunk_ms=50 + signal * (5 * 2048 / 44100 * 1000 if is_s2 else 160), prefill_ms=50)
    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=runtime, last_telemetry=metrics, actual_backends={"mlx": ["vocoder"]}, list_voices=lambda: ["r"], stream=stream),
        role_name="r",
        config=tts_provider.StreamVoxProviderConfig(model=model),
    )
    provider._mac_playout = tts_provider._MacPlayout("previous", 0.0, previous)
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    chunks = iter(provider.stream_segment("先检查一下麦克风，然后打开日历。你还可以随时叫我停下来。", "t"))
    first = next(chunks)
    started = clock[0]
    assert started * 1000 < max_start
    available = len(first.pcm16) / (2 * rate)
    for chunk in chunks:
        if chunk.pcm16:
            assert clock[0] - started <= available
            available += len(chunk.pcm16) / (2 * rate)


@pytest.mark.parametrize(
    "same_reply, pause, must_wait", [(True, 0.0, False), (False, 0.0, True), (True, 3.0, True)]
)
def test_mac_only_reuses_unplayed_audio_in_the_same_reply(monkeypatch, same_reply, pause, must_wait):
    """上一句还有足够的音频在播放时，下一句无需重新起播。换代或长停顿后应重新保护。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    runtime = SimpleNamespace(sample_rate=24000)
    emitted = []

    def stream(*args, **kwargs):
        for _ in range(12):
            clock[0] += 0.1
            emitted.append(True)
            yield np.full(3840, 0.1, np.float32)

    metrics = SimpleNamespace(first_chunk_ms=50 + 0.96 * 160, prefill_ms=50)
    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=runtime, last_telemetry=metrics, actual_backends={"mlx": ["vocoder"]}, list_voices=lambda: ["r"], stream=stream),
        role_name="r",
        config=tts_provider.StreamVoxProviderConfig(model="breeze-tts-2-gguf"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    first_segment = list(provider.stream_segment("我有一个好主意。", "g1"))
    assert first_segment[-1].is_final
    clock[0] += pause
    emitted.clear()
    second = iter(provider.stream_segment("我们去看大海吧。", "g1" if same_reply else "g2"))
    assert next(second).pcm16
    assert (len(emitted) > 1) is must_wait
    assert sum(bool(c.pcm16) for c in second) == 11


def test_mac_breeze_observes_previous_decode_speed_without_counting_prefill(monkeypatch):
    """Breeze 没有独立的逐帧历史速率，上一句慢速时同样要防止过早起播。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    runtime = SimpleNamespace(sample_rate=24000)

    def stream(text, **kwargs):
        delays = [300] + [232] * 12 if text == "前句" else [
            621, 152, 152, 155, 189, 183, 166, 192, 186, 168, 175, 263, 156, 143, 176, 168,
            153, 163, 192, 153, 164, 190, 161, 142, 131, 236, 203, 151, 133, 217, 174, 169, 165,
        ]
        for delay in delays:
            clock[0] += delay / 1000
            yield np.full(3840, 0.125, np.float32)

    metrics = SimpleNamespace(first_chunk_ms=50 + 0.912 * 160, prefill_ms=50)
    provider = tts_provider.StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=runtime, last_telemetry=metrics, actual_backends={"mlx": ["vocoder"]}, list_voices=lambda: ["r"], stream=stream),
        role_name="r",
        config=tts_provider.StreamVoxProviderConfig(model="breeze-tts-2-gguf"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    assert list(provider.stream_segment("前句", "first"))[-1].is_final
    before = clock[0]
    packets = iter(provider.stream_segment("别担心，我们慢慢来。深呼吸，放轻松。", "next"))
    first = next(packets)
    start = clock[0]
    assert start - before < 1.7
    available = len(first.pcm16) / 48000
    for packet in packets:
        if packet.pcm16:
            assert clock[0] - start <= available
            available += len(packet.pcm16) / 48000


def test_s2_metal_uses_measured_headroom_instead_of_full_second(monkeypatch):
    """首包的成本接近实时，但稳定段仅落后几十毫秒。下一句不应多积压一秒。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    intervals_ms = [280, 143, 180, 191, 182, 182, 181, 185, 198, 186, 189, 195, 196, 188,
                    193, 186, 198, 183, 199, 187, 186, 195, 183, 188, 192, 209, 183, 184, 184, 182]

    def stream(*args, **kwargs):
        for i, delta in enumerate(intervals_ms):
            clock[0] += delta / 1000
            frames = (5, 3)[i] if i < 2 else 4
            yield np.full(2048 * frames, 0.25, np.float32)

    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=44100),
        actual_backends={"mlx": ["slow", "fast", "codec_decoder"]},
        last_telemetry=SimpleNamespace(first_chunk_ms=280, prefill_ms=40),
        list_voices=lambda: ["r"], stream=stream,
    )
    provider = tts_provider.StreamVoxTtsProvider(
        engine=engine, role_name="r",
        config=tts_provider.StreamVoxProviderConfig(model="s2-pro-4b-gguf"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    for generation in ("cold", "warm"):
        before = clock[0]
        packets = iter(provider.stream_segment("先检查一下麦克风，然后打开日历。你还可以随时叫我停下来。", generation))
        first = next(packets)
        start = clock[0]
        assert start - before < (0.68 if generation == "cold" else 0.85)
        available = len(first.pcm16) / 88200
        for packet in packets:
            if packet.pcm16:
                assert clock[0] - start <= available
                available += len(packet.pcm16) / 88200


@pytest.mark.parametrize(
    "initial_ms,prefill_ms,timestamps,limit",
    [
        (257, 171, [257, 360, 473, 589, 700], 260),
        (359, 226, [359, 515, 703, 907, 1287, 1473, 1630, 1853, 1971, 2111, 2251, 2383,
                    2503, 2628, 2759, 2879, 2997, 3128, 3251, 3377, 3510, 3632, 3758, 3882, 4018], 1100),
    ],
)
def test_voxcpm_metal_observes_decode_speed_before_start(monkeypatch, initial_ms, prefill_ms, timestamps, limit):
    """GPU 争用时曾在第 8 块前短缺约 374 ms，正常时首包应立即可听。"""
    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]

    def stream(*args, **kwargs):
        for at in timestamps:
            clock[0] = at / 1000
            yield np.full(7680, 0.25, np.float32)

    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=48000),
        actual_backends={"llama": "metal", "mlx": ["locdit"]},
        last_telemetry=SimpleNamespace(first_chunk_ms=initial_ms, prefill_ms=prefill_ms),
        list_voices=lambda: ["r"], stream=stream,
    )
    provider = tts_provider.StreamVoxTtsProvider(
        engine=engine, role_name="r", config=tts_provider.StreamVoxProviderConfig(model="voxcpm2-gguf"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    chunks = iter(provider.stream_segment("先检查一下麦克风，然后打开日历。你还可以随时叫我停下来。", "turn"))
    first = next(chunks)
    start = clock[0]
    assert start * 1000 < limit
    available = len(first.pcm16) / 96000
    for item in chunks:
        if item.pcm16:
            assert clock[0] - start <= available
            available += len(item.pcm16) / 96000


def test_s2_steady_chunks_buffer_one_more_packet_near_real_time():
    """复现上句接近实时、当句中途有两次停顿的包时序。"""
    start = tts_provider._MacPlaybackStart(
        model="s2-pro-4b-gguf", text_length=28, first_ms=5 * 2048000 / 44100,
        initial_rtf=0.963, previous_rtf=0.97, previous_deficit_ms=0, startup_ms=262,
    )
    arrivals = [262, 397, 583, 765, 941, 1145, 1340, 1532, 1737, 1944, 2138, 2328, 2541, 2733,
                2921, 3242, 3443, 3749, 3942, 4141, 4342, 4554, 4742, 4928, 5121, 5328, 5510, 5725,
                5918, 6101, 6298, 6436]
    assert start.needs_buffer()
    began = None
    total = 0.0
    for i, at in enumerate(arrivals):
        frames = (5, 3)[i] if i < 2 else (2 if i == len(arrivals) - 1 else 4)
        duration = frames * 2048000 / 44100
        if began is not None:
            assert at <= began + total
        total += duration
        if i and began is None and start.ready(i + 1, at - arrivals[0], total, duration):
            began = at
    assert began == 765


def test_breeze_reserves_a_short_packet_when_switching_to_longer_sentences():
    """160 ms 首包已慢，前句虽快也不应立即播放。下一包 80 ms 足够覆盖 21 ms 的缺口。"""
    start = tts_provider._MacPlaybackStart(
        model="breeze-tts-2-gguf", text_length=19, first_ms=160.0,
        initial_rtf=0.81, previous_rtf=0.87, previous_deficit_ms=0, startup_ms=191.1,
    )
    assert start.needs_buffer()
    assert start.ready(count=2, decode_ms=63, total_ms=240, latest_ms=80)


def test_one_frame_start_handles_ramp_to_larger_steady_packets():
    """首个 S2 只有一帧，即使第二块较快也要覆盖第三包和后续持续缺口。"""
    for factor in (1.1, 1.65, 2.05):
        unit = 2048000 / 44100
        start = tts_provider._MacPlaybackStart(
            model="s2-pro-4b-gguf",
            text_length=20,
            first_ms=unit,
            startup_ms=145,
            initial_rtf=factor,
            previous_rtf=0.0,
            estimated_ms=4950.0,
        )
        assert start.needs_buffer()
        elapsed = total = 0.0
        first = None
        for i, n in enumerate([1, 2] + [4] * 24):
            packet = n * unit
            elapsed += packet * factor
            if first is not None:
                assert elapsed <= first + total
            total += packet
            if i and first is None and start.ready(i + 1, elapsed - factor * unit, total, packet):
                first = elapsed
        assert first and first < elapsed * 0.85


def test_qwen_gpu_start_conserves_only_the_needed_prebuffer():
    kw = dict(text_length=15, first_ms=160.0, initial_rtf=0.65, previous_rtf=0.71, startup_ms=121.0)
    q = tts_provider._MacPlaybackStart("qwen3-tts-clone-1.7b-gguf", **kw)
    assert q.needs_buffer()
    assert q.ready(2, 112.0, 320.0, 160.0)
    q = tts_provider._MacPlaybackStart(
        "qwen3-tts-clone-0.6b-gguf", **dict(kw, initial_rtf=0.42, previous_rtf=0.46, startup_ms=77.0)
    )
    assert not q.needs_buffer()


def test_spoken_budget_handles_english_words_not_just_ascii_characters():
    from companion.audio.providers.tts_provider import _estimate_speech_ms

    short = _estimate_speech_ms("Let's open the window.")
    assert 1500 < short < 3500
    assert _estimate_speech_ms("今天先检查一下麦克风。") > 2000
    assert _estimate_speech_ms("今天下午两点开会，晚上九点到家。") > _estimate_speech_ms("下午开会。")


@pytest.mark.parametrize(
    ("model", "packet_ms", "first_cost", "prior"),
    [("moss-tts-nano-onnx", 80.0, 0.19, 0.11), ("qwen3-tts-clone-0.6b-gguf", 160.0, 0.43, 0.48)],
)
def test_cold_prefill_is_not_a_sustained_rate(model, packet_ms, first_cost, prior):
    """首包包含一次性预填充。预填充长、生成快且上一句无欠载时不多等一包。"""
    budget = dict(
        model=model,
        text_length=17,
        first_ms=packet_ms,
        initial_rtf=first_cost,
        previous_rtf=prior,
        startup_ms=210.0,
    )
    assert not tts_provider._MacPlaybackStart(**budget, previous_deficit_ms=0.0).needs_buffer()
    assert tts_provider._MacPlaybackStart(**budget, previous_deficit_ms=120.0).needs_buffer()


def test_breeze_rolling_reserve_absorbs_a_slowdown_after_start():
    """在刚好实时的首段后，剩余部分持续慢一成，不能把语音提前放空。"""
    policy = tts_provider._MacPlaybackStart(
        model="breeze-tts-2-gguf",
        text_length=35,
        first_ms=80.0,
        initial_rtf=1.1,
        previous_rtf=1.04,
        startup_ms=120.0,
        estimated_ms=11200.0,
    )
    start = None
    at = amount = 0
    for i in range(140):
        at += 120 if i == 0 else (80 if i < 30 else 89)
        if start is not None:
            assert at <= start + amount
        amount += 80
        if i and start is None and policy.ready(i + 1, at - 120, amount, 80):
            start = at
    assert start and start < 1750
