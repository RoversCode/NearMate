"""在准备过原模型的 Apple Silicon 主机上对照原始 ONNX CPU 推理。"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
MODELS = ROOT / "backend/ckpt"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin"
    or platform.machine() != "arm64"
    or os.getenv("NEARMATE_TEST_MAC_MODELS") != "1",
    reason="需要 Apple Silicon、原始模型和 NEARMATE_TEST_MAC_MODELS=1",
)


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
        "import sys, streamvox.families.qwen3.runtime\n"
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
