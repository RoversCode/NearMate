"""Don't compare Apple's preconverted model with itself as the universal GGUF control."""

import json
import pytest
from installer.macos import benchmark


def test_reference_selection_requires_original_gguf(tmp_path):
    name = "s2-pro-4b-gguf"
    root = tmp_path / name
    root.mkdir()
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"model": name, "apple": {"format": "streamvox.apple.1"}}))
    with pytest.raises(ValueError, match="--models"):
        benchmark.reference_models(tmp_path, [name])
    manifest.write_text(json.dumps({"model": name, "assets": []}))
    with pytest.raises(ValueError, match="GGUF"):
        benchmark.reference_models(tmp_path, [name])
    manifest.write_text(json.dumps({"model": name, "assets": [{"path": "ckpt/slow_hf_q8_0.gguf"}]}))
    assert benchmark.reference_models(tmp_path, [name]) == [name]


def test_implicit_reference_suite_is_limited_to_s2_and_breeze(tmp_path):
    for name in ("s2-pro-4b-gguf", "breeze-tts-2-gguf"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "manifest.json").write_text(
            json.dumps({"model": name, "assets": [{"path": "ckpt/x.gguf"}]})
        )
    assert set(benchmark.reference_models(tmp_path, None)) == {"s2-pro-4b-gguf", "breeze-tts-2-gguf"}
