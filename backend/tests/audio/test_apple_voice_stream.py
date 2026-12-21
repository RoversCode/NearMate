"""在 Apple Silicon 上检查 SDK 的打包布局和 NearMate 六款音色的预热、打断与重播。"""

from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "backend/data/streamvox/ckpts"
INSTALLED = Path.home() / "Library/Application Support/NearMate/streamvox/ckpts"
VOICES = Path(os.environ.get("NEARMATE_TEST_MAC_TTS_DIR", str(SOURCE if SOURCE.is_dir() else INSTALLED))).resolve()
S2 = VOICES / "s2-pro-4b-gguf/ckpt"
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or platform.machine() != "arm64" or os.getenv("NEARMATE_TEST_MAC_MODELS") != "1",
    reason="需要原始模型、Apple Silicon 和 NEARMATE_TEST_MAC_MODELS=1",
)


@pytest.mark.parametrize("bits", [3, 4])
@pytest.mark.parametrize("group_size", [64, 128])
def test_weight_packing_preserves_row_boundaries_and_improves_error(bits, group_size):
    import mlx.core as mx
    from streamvox.backends.apple.voice_transformer import pack_q8

    rng = np.random.default_rng(2026)
    blocks = rng.integers(-127, 128, (129, 80, 34), dtype=np.int8)
    blocks[..., :2] = (
        rng.uniform(0.0001, 0.002, blocks.shape[:2]).astype(np.float16).view(np.int8).reshape(129, 80, 2)
    )
    blocks[0] = 0
    raw = blocks.view(np.uint8)
    w, scale, offset = pack_q8(raw, bits, group_size=group_size)
    assert w.shape == (129, 80 * bits)
    assert scale.shape == offset.shape == (129, 2560 // group_size)
    decoded = np.asarray(mx.dequantize(w, scale, offset, bits=bits, group_size=group_size))
    original = (blocks[:, :, 2:] * blocks[:, :, :2].view(np.float16)).reshape(129, -1)
    assert decoded.shape == original.shape
    assert np.array_equal(decoded[0], original[0])
    # 每组共享一对比例与偏移。不同组长有不同的误差下限，分别和 MLX 同布局比较。
    standard = mx.quantize(mx.array(original), group_size=group_size, bits=bits)
    reference = np.asarray(mx.dequantize(*standard, group_size=group_size, bits=bits))
    error = np.linalg.norm(decoded.astype("f") - original)
    assert error < 0.95 * np.linalg.norm(reference.astype("f") - original)
    if group_size == 64:
        assert error / np.linalg.norm(original.astype("f")) < (0.14 if bits == 3 else 0.073)


def test_calibrated_packing_does_not_cross_groups_or_mix_rows():
    import mlx.core as mx
    from streamvox.backends.apple.voice_transformer import pack_q8

    rng = np.random.default_rng(781)
    blocks = rng.integers(-127, 128, (3, 12, 34), dtype=np.int8)
    blocks[..., :2] = np.array([0.001], dtype=np.float16).view(np.int8)
    blocks[1, :4] = 0
    blocks[2, 4:8] = 0
    raw = blocks.view(np.uint8)
    importance = mx.array(np.linspace(0.01, 3, 384, dtype=np.float32))
    packed = pack_q8(raw, 3, importance, group_size=128)
    full = np.asarray(mx.dequantize(*packed, bits=3, group_size=128))
    for start in (0, 4, 8):
        sub = pack_q8(
            raw[:, start : start + 4].copy(), 3, importance[start * 32 : start * 32 + 128], group_size=128
        )
        actual = np.asarray(mx.dequantize(*sub, bits=3, group_size=128))
        np.testing.assert_array_equal(actual, full[:, start * 32 : start * 32 + 128])
    with pytest.raises(ValueError):
        pack_q8(raw[:, :6].copy(), 3, group_size=128)


def test_unrecognized_gguf_cannot_run_specialized_graph(tmp_path):
    from streamvox.backends.apple.voice_transformer import VoiceTransformer

    file = tmp_path / "fast_hf_q8_0.gguf"
    file.write_bytes(b"GGUF" + b"\\0" * 100)
    with pytest.raises(ValueError, match="摘要|版本"):
        VoiceTransformer(file)


def test_qwen_and_ernie_rotary_layout_and_s2_candidate_set():
    import mlx.core as mx
    from streamvox.backends.apple.voice_transformer import VoiceTransformer

    def check_weights(layers):
        # 3.1 保留通用 GGUF Q8_0，原生清单则固定离线校准的 8 位投影。
        for layer in layers:
            for index, width in ((1, 2560), (4, 4096), (6, 2560), (7, 9728)):
                packed, scales, offsets = layer[index]
                assert packed.dtype == mx.uint32 and packed.shape[-1] * 32 == width * 8
                assert scales.shape == offsets.shape and scales.shape[-1] * 32 == width

    native = (S2 / "s2_slow.mlx.json").is_file()

    model = VoiceTransformer(S2 / ("s2_slow.mlx.json" if native else "slow_hf_q8_0.gguf"))
    try:
        assert model.head_rows == 4097
        assert model.head_dim == 128
        assert model.traditional is False
        check_weights(model.layers)
        assert mx.get_active_memory() < 4400 * 1024**2
    finally:
        model.close()
    model = VoiceTransformer(S2 / ("s2_fast.mlx.json" if native else "fast_hf_q8_0.gguf"))
    try:
        assert model.head_rows == 4096
        assert model.traditional is True
        check_weights(model.layers)
    finally:
        model.close()


@pytest.mark.parametrize("model", [
    "moss-tts-nano-onnx", "s2-pro-4b-gguf", "breeze-tts-2-gguf",
    "qwen3-tts-clone-0.6b-gguf", "qwen3-tts-clone-1.7b-gguf", "voxcpm2-gguf",
])
def test_saved_voice_uses_metal_and_survives_interruption(model, tmp_path, monkeypatch):
    """覆盖已确认音色首次升级、跨线程关闭流和重播，不访问用户目录。"""
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    import hashlib
    import shutil

    import yaml
    from companion.audio.providers.tts_provider import StreamVoxProviderConfig, StreamVoxTtsProvider
    from companion.core.character_voice_service import CharacterVoiceService
    from companion.core.voice_setup_assets import read_model_catalog

    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path / "isolated"))
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "macos")
    card = ROOT / "backend/data/character-cards/huohua"
    binding = yaml.safe_load((card / "card.yaml").read_bytes())["meta"]["voice_binding"]
    reference = card / binding["reference_audio_path"]
    native = "apple" in json.loads((VOICES / model / "manifest.json").read_bytes())
    pin = read_model_catalog(ROOT / "installer/model-catalog.json", universal=not native)[model]
    assert hashlib.sha256((VOICES / model / "manifest.json").read_bytes()).hexdigest() == pin["manifest_sha256"]
    selection = {"onnx_provider": "cpu", "llama_backend": "metal"}
    execution = tmp_path / "execution.json"
    execution.write_text(json.dumps({"schema_version": 1, "selection": selection, "model_directory": str(VOICES)}))
    context = {
        "card_id": "huohua", "role_name": "test", "model_id": model,
        "model_revision": pin["revision"], "manifest_sha256": pin["manifest_sha256"],
        "reference_audio_sha256": hashlib.sha256(reference.read_bytes()).hexdigest(),
        "prompt_text": binding["prompt_text"], "seed": 42, "inference_options": {}, "execution": selection,
    }
    fingerprint = hashlib.sha256(json.dumps(
        context, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    context.update(fingerprint=fingerprint, reference_audio=str(reference))
    setup = tmp_path / "voice-setup.json"
    setup.write_text(json.dumps({"schema_version": 2, "phase": "ready", "is_ready": True,
                                 "model_id": model, "role_name": "test", "context": context}))
    directory = tmp_path / "voices" / fingerprint
    legacy = directory / "prompts" / model / "test.npz"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"legacy")
    shutil.copyfile(reference, directory / ("reference" + reference.suffix))
    config = StreamVoxProviderConfig(
        model=model, role_name="test", streamvox_seed=42, device="gpu", **selection,
        model_directory=VOICES / model, voice_directory=directory,
        execution_config_path=execution, voice_setup_path=setup,
    )
    provider = StreamVoxTtsProvider(config=config)
    try:
        assert legacy.read_bytes() == b"legacy"
        assert provider.list_roles() == ["test"]
        actual = provider.runtime_state()["actual_backends"]
        assert actual.get("mlx") or actual.get("llama") == "metal"
        if native:
            assert actual.get("mlx") and not actual.get("onnx_sessions")
        if model == "moss-tts-nano-onnx":
            assert provider._engine.runtime_info.metadata["engine_mode"] == ("mlx" if native else "gguf")
        profile = provider.get_prompt_data(role_name="test")
        assert profile.references and profile.references[0].prompt_text == binding["prompt_text"]
        prompt, digest = CharacterVoiceService(hub=None, assistant_process_supervisor=None).prompt_data_signature(profile)
        assert prompt == binding["prompt_text"].strip() and digest == profile.references[0].audio_sha256

        def stream():
            return provider.stream_segment("请帮我打开日历。", "turn")

        with closing(stream()) as first:
            start = next(first).pcm16
        assert start
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(lambda: list(stream())).result(timeout=120)
        assert result[-1].is_final
        pcm = b"".join(item.pcm16 for item in result)
        assert pcm.startswith(start) and any(pcm)
        assert b"".join(item.pcm16 for item in stream()) == pcm
    finally:
        provider._engine.shutdown()
