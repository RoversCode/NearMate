"""在准备过原模型的 Apple Silicon 主机上对照原始 ONNX CPU 推理。"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
VOICES = ROOT / "backend/data/streamvox/ckpts"
MODELS = ROOT / "backend/ckpt"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin"
    or platform.machine() != "arm64"
    or os.getenv("NEARMATE_TEST_MAC_MODELS") != "1",
    reason="需要 Apple Silicon、原始模型和 NEARMATE_TEST_MAC_MODELS=1",
)


@pytest.mark.parametrize("kind", ["locenc", "locdit_estimator"])
def test_voxcpm_local_network_keeps_original_values_and_bounded_weights(kind):
    import mlx.core as mx
    from companion.audio.apple.voxcpm import DiffusionEstimator, LocalEncoder
    from streamvox.models.voxcpm2.locdit_ort import LocDiTEulerOrtRunner
    from streamvox.models.voxcpm2.ort_runtime import create_ort_session

    model = VOICES / "voxcpm2-gguf/ckpt" / f"{kind}.onnx"
    reference, _ = create_ort_session(str(model), prefer_gpu=False)
    rng = np.random.default_rng(123)
    memory_before = mx.get_active_memory()
    local = LocalEncoder(model) if kind == "locenc" else DiffusionEstimator(model)
    try:
        if kind == "locenc":
            for frames in [1, 3, 10]:
                data = {"patches": rng.standard_normal((1, frames, 4, 64), dtype=np.float32)}
                expected = reference.run(None, data)[0]
                actual = local.run(None, data)[0]
                np.testing.assert_allclose(actual, expected, atol=5e-5, rtol=5e-5)
        else:
            span = np.linspace(1, 0, 11, dtype=np.float32)
            args = {
                "x": rng.standard_normal((1, 64, 4), dtype=np.float32),
                "cond": rng.standard_normal((1, 64, 4), dtype=np.float32),
                "mu": rng.standard_normal((1, 2048), dtype=np.float32),
                "t_span": span + (np.cos(np.pi * 0.5 * span) - 1 + span),
                "use_cfg_zero_star": True,
                "cfg_value": 2.0,
            }
            expected = LocDiTEulerOrtRunner(reference).solve_euler(**args)
            np.testing.assert_allclose(local.solve_euler(**args), expected, atol=5e-5, rtol=5e-5)
        # 每个模型的投影矩阵只需保存可无损恢复的高位，避免在 16 GB 机器上各占 800+ MiB。
        assert mx.get_active_memory() - memory_before < 500 * 1024**2
    finally:
        local.close()


def test_smart_turn_fixed_window_matches_cpu_and_original_transformers():
    from companion.audio.apple.smart_turn import AppleSmartTurn
    from companion.audio.apple.whisper_features import SmartTurnFeatures
    from companion.audio.bootstrap.smart_turn_runtime import (
        SMART_TURN_MODEL_NAME,
        SmartTurnRuntimeConfig,
        build_smart_turn_input_features,
        create_onnx_session,
    )

    config = SmartTurnRuntimeConfig(model_path=MODELS / SMART_TURN_MODEL_NAME)
    cpu = create_onnx_session(config)
    apple = AppleSmartTurn(config.model_path)
    frontend = SmartTurnFeatures()
    rng = np.random.default_rng(42)
    for samples in [np.zeros(128000, np.float32), rng.standard_normal(128000, dtype=np.float32)]:
        ref = build_smart_turn_input_features(samples, config)
        features = frontend.extract(samples)
        np.testing.assert_allclose(features, ref, atol=2e-7, rtol=0)
        prob = cpu.run(None, {"input_features": ref})[0].item()
        assert apple.predict(features) == pytest.approx(prob, abs=1e-4)


def test_reusing_qwen_voice_does_not_load_scipy():
    """已保存音色的播放进程不应为了参考音频的窗函数加载信号处理库。"""
    import subprocess

    program = (
        "import sys, streamvox.models.qwen3.runtime\n"
        "print([name for name in ('scipy.signal', 'scipy.fft', 'numba') if name in sys.modules])\n"
    )
    modules = subprocess.check_output([sys.executable, "-I", "-c", program], text=True).strip()
    assert modules == "[]"


def test_qwen_clone_mel_features_retain_original_fft():
    from scipy.fft import rfft
    from scipy.signal.windows import hann
    from streamvox.utils.mel import MelExtractor

    audio = np.random.default_rng(47).normal(size=24000).astype(np.float32)
    extractor = MelExtractor()
    window = hann(1024, sym=False).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(audio, 384, mode="reflect"), 1024)[::256]
    spectrum = rfft(frames * window, n=1024, axis=1)
    magnitude = np.sqrt(np.abs(spectrum) ** 2 + 1e-9).T
    expected = np.log(np.maximum(extractor.mel_basis @ magnitude, 1e-5)).T
    np.testing.assert_array_equal(extractor.extract(audio), expected)


def test_s2_reference_voice_keeps_exact_codebook_ids():
    """Metal 预处理要保留十层声学码，不允许用较低精度缩短建音色时间。"""
    from streamvox.audio_io import load
    from streamvox.models.s2_pro.codec import TrueStreamingCodecEncoderOrtRuntime

    def create(providers):
        return TrueStreamingCodecEncoderOrtRuntime(
            VOICES / "s2-pro-4b-gguf/ckpt",
            providers=providers,
            encode_name="codec_encode.onnx",
            meta_name="codec_true_streaming_meta.json",
        )

    source = ROOT / "backend/data/character-cards/huohua/voice/reference.wav"
    audio, _ = load(source, sr=44100)
    expected = create(["CPUExecutionProvider"]).encode_audio(audio)
    import mlx.core as mx

    before = mx.get_active_memory()
    fast = create(["MLX", "CPUExecutionProvider"])
    assert mx.get_active_memory() - before < 150 * 1024**2
    result = fast.encode_audio(audio)
    assert getattr(fast, "active_provider", None) == "MLX"
    np.testing.assert_array_equal(result, expected)


def test_asr_short_utterances_reuse_one_right_sized_batch(monkeypatch):
    """相同短句反复听写不再分配每次 8192 个位置的 llama 输入区。"""
    from dataclasses import replace

    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.audio.qwen_asr_gguf.inference import llama
    from companion.audio.qwen_asr_gguf.inference.audio import load_audio

    qwen = build_qwen_asr_config_from_model_dir(MODELS / "qwen_asr")
    config = replace(
        qwen, engine=replace(qwen.engine, onnx_provider="mlx", llm_backend="metal", verbose=False)
    )
    engine = create_qwen_asr_engine(config)
    allocations = []
    original_init = llama.LlamaBatch.__init__

    def count_allocation(self, size, *args, **kwargs):
        allocations.append(size)
        original_init(self, size, *args, **kwargs)

    monkeypatch.setattr(llama.LlamaBatch, "__init__", count_allocation)
    try:
        audio = load_audio(str(ROOT / "backend/data/character-cards/huohua/voice/reference.wav"))
        texts = [
            engine.asr(audio, context="", language="Chinese", chunk_size_sec=12.0, memory_chunks=1).text
            for _ in range(2)
        ]
        assert texts[0] and texts[0] == texts[1]
        assert len(allocations) == 1 and 0 < allocations[0] < 8192, allocations
        import ctypes

        slots = llama.llama.llama_n_ctx
        slots.argtypes = [ctypes.c_void_p]
        slots.restype = ctypes.c_uint32
        assert slots(engine.ctx.ptr) == 1024
        # 保留原有的 512 个生成位置，长上下文会扩充到最初的完整容量。
        engine.asr(audio, context="语音" * 600, language="Chinese", chunk_size_sec=12.0, memory_chunks=1)
        assert slots(engine.ctx.ptr) == engine.config.n_ctx
    finally:
        engine.shutdown()
        engine.shutdown()


def test_s2_grows_native_cache_and_can_restore_existing_voice(tmp_path, monkeypatch):
    """实际读取 llama.cpp 分配的槽数，通过 512 帧边界后必须保留旧前缀。"""
    import ctypes

    from streamvox import TTSEngine
    from streamvox.models.s2_pro import llama

    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path))
    monkeypatch.setenv("NEARMATE_MAC_TTS_REFERENCE", "1")
    engine = TTSEngine(
        model=str(VOICES / "s2-pro-4b-gguf"),
        device="cpu",
        llama_backend="metal",
        onnx_provider="cpu",
        verify_model_sha256=True,
    )
    try:
        slow = engine.runtime.slow
        slots = llama.llama.llama_n_ctx
        slots.argtypes = [ctypes.c_void_p]
        slots.restype = ctypes.c_uint32
        assert slots(slow.context.ptr) == 512
        inputs = np.zeros((slow.num_codebooks + 1, 512), dtype=np.int64)
        inputs[0] = slow.im_end_id
        slow.prefill(inputs)
        state = slow.snapshot_state()
        actual, hidden = slow.decode_values(inputs[:, :1], 512)
        assert slots(slow.context.ptr) >= 513
        slow.restore_state(state)
        logits, reference = slow.decode_values(inputs[:, :1], 512)
        np.testing.assert_array_equal(actual, logits)
        np.testing.assert_array_equal(hidden, reference)
        assert engine.runtime.config.n_ctx == 12288
    finally:
        engine.shutdown()


@pytest.mark.parametrize("model", ["qwen3-tts-clone-0.6b-gguf", "voxcpm2-gguf"])
def test_tts_short_turns_do_not_allocate_long_document_caches(model, tmp_path, monkeypatch):
    import ctypes

    from streamvox import TTSEngine

    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path))
    engine = TTSEngine(
        model=str(VOICES / model),
        device="cpu",
        llama_backend="metal",
        onnx_provider="cpu",
        verify_model_sha256=True,
    )
    try:
        runtime = engine.runtime
        if model.startswith("qwen3"):
            from streamvox.models.qwen3 import llama

            contexts = [runtime.talker_ctx]
        else:
            from streamvox.models.voxcpm2 import llama

            contexts = [runtime.base_lm.ctx, runtime.residual_lm.ctx]
        slots = llama.llama.llama_n_ctx
        slots.argtypes = [ctypes.c_void_p]
        slots.restype = ctypes.c_uint32
        assert [slots(ctx.ptr) for ctx in contexts] == [512] * len(contexts)
        for ctx in contexts:
            batch = llama.LlamaBatch(4, embd_dim=ctx.model.n_embd, n_seq_max=1)
            value = np.zeros((1, ctx.model.n_embd), np.float32)
            batch.set_embd(value, pos=0, seq_id=0)
            assert ctx.decode(batch) == 0
            ctx.reserve(513)
            assert slots(ctx.ptr) >= 513
            batch.set_embd(value, pos=1, seq_id=0)
            assert ctx.decode(batch) == 0
    finally:
        engine.shutdown()


def test_moss_one_session_reproduces_both_original_graphs():
    """逐个对照全局隐藏状态和十二层键值，包含实际的连续解码和带补零的输入。"""
    from companion.audio.apple.moss import MossGlobalSession
    from streamvox.models.moss_tts_nano.common import build_onnx_session

    folder = VOICES / "moss-tts-nano-onnx/ckpt/MOSS-TTS-Nano-100M-ONNX"
    prefill = folder / "moss_tts_prefill.onnx"
    step = folder / "moss_tts_decode_step.onnx"
    reference = build_onnx_session(prefill, ["CPUExecutionProvider"])
    decoder = build_onnx_session(step, ["CPUExecutionProvider"])
    combined = MossGlobalSession(prefill, step)
    rng = np.random.default_rng(42)
    for n, padding in ((1, 0), (7, 2), (77, 0), (128, 0), (177, 0)):
        ids = rng.integers(0, 1025, (1, n, 17), dtype=np.int32)
        attention = np.ones((1, n), dtype=np.int32)
        attention[:, :padding] = 0
        inputs = {"input_ids": ids, "attention_mask": attention}
        original = reference.run(None, inputs)
        result = combined.run(None, inputs)
        for ref, value in zip(original, result, strict=True):
            np.testing.assert_array_equal(value, ref)
        for index in range(4):
            inputs = {
                "input_ids": rng.integers(0, 1025, (1, 1, 17), dtype=np.int32),
                "past_valid_lengths": np.asarray([n - padding + index], dtype=np.int32),
                **{k.name: v for k, v in zip(decoder.get_inputs()[2:], result[1:], strict=True)},
            }
            original = decoder.run(None, inputs)
            result = combined.run(None, inputs)
            for ref, value in zip(original, result, strict=True):
                np.testing.assert_array_equal(value, ref)


def test_moss_cache_reuses_only_reference_and_template_and_resets_when_voice_changes(monkeypatch):
    """下一句只算本句新增的 token，改参考音色会刷新缓存。"""
    import json

    from companion.audio.apple.moss import MossGlobalSession
    from streamvox.models.moss_tts_nano.common import build_onnx_session

    folder = VOICES / "moss-tts-nano-onnx/ckpt/MOSS-TTS-Nano-100M-ONNX"
    manifest = json.loads((folder / "browser_poc_manifest.json").read_text())
    prefill = folder / "moss_tts_prefill.onnx"
    reference = build_onnx_session(prefill, ["CPUExecutionProvider"])
    combined = MossGlobalSession(prefill, folder / "moss_tts_decode_step.onnx", manifest=manifest)
    calls = []
    run = combined.session.run

    def track(outputs, feed):
        calls.append((feed["input_ids"].shape[1], feed["past_key_0"].shape[1]))
        return run(outputs, feed)

    monkeypatch.setattr(combined.session, "run", track)
    rng = np.random.default_rng(91)
    prefix = np.full((1, 13 + 111 + 1 + 56, 17), 1024, dtype=np.int32)
    prefix[0, :12, 0] = manifest["prompt_templates"]["user_prompt_prefix_token_ids"]
    prefix[0, 12, 0] = 6
    prefix[0, 13:124, 0] = 8
    prefix[0, 13:124, 1:] = rng.integers(0, 1024, (111, 16))
    prefix[0, 124, 0] = 7
    prefix[0, 125:, 0] = manifest["prompt_templates"]["user_prompt_after_reference_token_ids"]
    for n in (28, 8, 13, 66, 57):
        if n == 57:
            prefix[0, 45, 2] ^= 1
        suffix = rng.integers(10, 1025, (1, n, 17), dtype=np.int32)
        ids = np.concatenate([prefix, suffix], axis=1)
        inputs = {"input_ids": ids, "attention_mask": np.ones(ids.shape[:2], dtype=np.int32)}
        expected = reference.run(None, inputs)
        actual = combined.run(None, inputs)
        for left, right in zip(expected, actual, strict=True):
            np.testing.assert_array_equal(left, right)
        fed, reused = calls[-1]
        assert fed + reused == ids.shape[1]
        if n in (28, 57):
            assert reused == 0
        else:
            assert 150 <= reused <= prefix.shape[1]


def test_moss_engine_shares_weights_and_loads_reference_encoder_on_demand(monkeypatch, tmp_path):
    import onnxruntime as ort
    from companion.audio.apple.moss import MossGlobalSession
    from streamvox import TTSEngine

    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path / "streamvox"))
    loaded = []
    session_init = ort.InferenceSession.__init__

    def record(session, path, *args, **kwargs):
        loaded.append(Path(path).name if not isinstance(path, bytes) else "<memory>")
        return session_init(session, path, *args, **kwargs)

    monkeypatch.setattr(ort.InferenceSession, "__init__", record)
    engine = TTSEngine(
        model=str(VOICES / "moss-tts-nano-onnx"), device="cpu", llama_backend="cpu", onnx_provider="cpu"
    )
    try:
        sessions = engine.runtime.core.llm.sessions
        assert isinstance(sessions["prefill"], MossGlobalSession)
        assert sessions["prefill"] is sessions["decode"]
        assert "moss_audio_tokenizer_encode.onnx" not in loaded
        engine.make_prompt(
            role_name="test",
            audio_path=str(ROOT / "backend/data/character-cards/huohua/voice/reference.wav"),
        )
        assert loaded.count("moss_audio_tokenizer_encode.onnx") == 1
        for phrase in ("今天的天气很好。", "我们去公园走走。"):
            chunks = list(engine.stream(phrase, role_name="test", seed=42))
            assert chunks and np.isfinite(np.concatenate(chunks)).all()
        assert loaded.count("moss_audio_tokenizer_encode.onnx") == 1
        assert not any(name in loaded for name in ("moss_tts_prefill.onnx", "moss_tts_decode_step.onnx"))
    finally:
        engine.shutdown()


@pytest.mark.parametrize("language", ["chinese", "multilingual"])
def test_sme_turn_matches_every_reference_logit_and_hidden_value(language):
    import subprocess

    import onnxruntime as ort
    from companion.audio.providers.text_eou_provider import (
        RealTextEouProvider,
        TextEouProviderConfig,
    )

    available = subprocess.check_output(["/usr/sbin/sysctl", "-in", "hw.optional.arm.FEAT_SME"], text=True)
    if available.strip() != "1":
        pytest.skip("本机没有 SME 指令")
    folder = MODELS / "turn_detector"
    engine = RealTextEouProvider(config=TextEouProviderConfig(model_dir=str(folder), lang=language))
    assert engine.uses_sme
    options = ort.SessionOptions()
    options.intra_op_num_threads = 6
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    ref = ort.InferenceSession(
        str(folder / f"{language}_best_model_q8.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    rng = np.random.default_rng(4004)
    for length in (0, 1, 8, 18, 32, 63, 68, 96, 127, 128):
        ids = rng.integers(100, 99000, size=(1, 128), dtype=np.int64)
        ids[:, length:] = 0
        inputs = {"input_ids": ids, "attention_mask": (ids != 0).astype(np.int64)}
        expected = ref.run(None, inputs)
        actual = engine._session.run(None, inputs)
        for left, right in zip(expected, actual, strict=True):
            np.testing.assert_array_equal(left, right)
