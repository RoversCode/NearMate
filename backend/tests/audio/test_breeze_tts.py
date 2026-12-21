"""Breeze 的模型目录、角色绑定、试听及对话参数使用相同契约。"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from companion.audio.providers.tts_provider import (
    StreamVoxProviderConfig,
    StreamVoxTtsProvider,
)
from companion.audio.streamvox_inference_options import (
    normalize_streamvox_inference_options,
)
from companion.core.streamvox_example_console_service import STREAMVOX_EXAMPLE_TARGETS
from companion.core.voice_setup_assets import MODEL_NAMES, read_model_catalog
from companion.prompt.streamvox_capabilities import create_streamvox_tag_sanitizer

MODEL = "breeze-tts-2-gguf"
ROOT = Path(__file__).resolve().parents[3]


def test_breeze_release_has_pinned_runtime_assets_and_license():
    models = read_model_catalog(ROOT / "installer/model-catalog.json", universal=True)
    assert MODEL_NAMES[MODEL] == "Breeze TTS 2"
    model = models[MODEL]
    assert model["revision"] == "58e63c94b99a2f6f2883aa02ebc0c3e54f7a278a"
    assert model["manifest_sha256"] == "910d5a4e80d5fd7cf51986822c83c7f8bfc1c38ce88826bbce2457f0a7c2312e"
    assert model["size_bytes"] == sum(item["size_bytes"] for item in model["files"])
    files = {f["path"] for f in model["files"]}
    assert {"MODEL_LICENSE", "LICENSE", "NOTICE"} <= files
    assert {"ckpt/depth.gguf", "ckpt/backbone.gguf", "ckpt/decoder_step.onnx"} <= files
    assert len([s for s in files if s.startswith("ckpt/")]) == 309


def test_breeze_example_tags_and_model_name_are_kept():
    assert MODEL in STREAMVOX_EXAMPLE_TARGETS
    sanitizer = create_streamvox_tag_sanitizer(MODEL)
    assert sanitizer.sanitize_sentence("[笑] 好的[不存在]。") == "[笑] 好的。"


def test_breeze_settings_are_identical_in_preview_and_stream():
    options = {"instruction": "说得温柔一点。", "cfg_scale": 1.2, "temperature": 0.8, "depth_top_k": 36}
    raw = {**options, "mode": 1, "icl": True, "language": "chinese", "seed": 18}
    provider = StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=SimpleNamespace(sample_rate=24000), list_voices=lambda: ["role"]),
        role_name="role",
        config=StreamVoxProviderConfig(model=MODEL, streamvox_seed=42, inference_options=raw),
    )
    assert normalize_streamvox_inference_options(MODEL, raw) == options
    assert provider._stream_inference_kwargs() == {**options, "seed": 42}


@pytest.mark.parametrize(
    "options",
    [
        {"cfg_scale": 2.0},
        {"instruction": 123},
        {"top_p": 0},
        {"temperature": float("inf")},
        {"depth_top_k": False},
        {"chunk_frames": 26},
        {"do_sample": "yes"},
    ],
)
def test_invalid_breeze_options_are_rejected_before_audio_generation(options):
    with pytest.raises((TypeError, ValueError)):
        normalize_streamvox_inference_options(MODEL, options)


def test_first_packet_override_survives_normalization_without_overriding_other_controls():
    value = {"first_chunk_frames": 1, "chunk_frames": 3}
    assert normalize_streamvox_inference_options(MODEL, value) == value
    assert normalize_streamvox_inference_options(MODEL, {}) == {}
    with pytest.raises(ValueError):
        normalize_streamvox_inference_options(MODEL, {"first_chunk_frames": 0})
