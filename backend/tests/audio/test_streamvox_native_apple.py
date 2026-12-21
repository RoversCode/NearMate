"""Check Apple-native selection without requiring real weights, GPU or network."""

from types import SimpleNamespace

import pytest


def test_require_both_moss_transformers_on_gpu():
    from companion.audio.streamvox_engine import check_moss_backend

    engine = SimpleNamespace(
        actual_backends={"mlx": ["global_lm", "local_lm", "audio_heads"], "onnx": "cpu"},
        runtime_info=SimpleNamespace(metadata={"engine_mode": "mlx"}),
    )
    check_moss_backend(engine, "moss-tts-nano-onnx", "metal")
    engine.actual_backends["mlx"] = ["global_lm"]
    with pytest.raises(RuntimeError):
        check_moss_backend(engine, "moss-tts-nano-onnx", "metal")


def test_native_asr_on_apple_only_and_never_mixed(monkeypatch, tmp_path):
    import companion.audio.bootstrap.qwen_asr_config as mod

    monkeypatch.setattr(mod, "resolve_local_audio_asset_paths", lambda: SimpleNamespace(repo_root=tmp_path))
    monkeypatch.setattr(mod, "is_apple_silicon", lambda: True)
    assert mod.build_qwen_asr_config_from_model_dir(tmp_path).assets.encoder_backend_fn.endswith(".onnx")
    (tmp_path / "asr_back.mlx.json").write_text("{}")
    with pytest.raises(ValueError, match="不完整"):
        mod.build_qwen_asr_config_from_model_dir(tmp_path)
    (tmp_path / "asr_front.mlx.json").write_text("{}")
    assert mod.build_qwen_asr_config_from_model_dir(tmp_path).assets.encoder_frontend_fn == "asr_front.mlx.json"
    monkeypatch.setattr(mod, "is_apple_silicon", lambda: False)
    assert mod.build_qwen_asr_config_from_model_dir(tmp_path).assets.encoder_frontend_fn.endswith(".onnx")


def test_native_assets_require_product_and_sdk_to_agree(monkeypatch):
    from companion.runtime_assets import apple
    from streamvox.assets import apple as sdk
    import pytest

    reg = {
        "model_id": "qwen3-asr-0.6b",
        "repository": "owner/asr",
        "revision": "a" * 40,
        "manifest_sha256": "b" * 64,
    }
    pin = dict(
        **reg,
        files=[
            {"path": "ckpt/asr_front.mlx.json", "size_bytes": 24, "sha256": "1" * 64},
            {"path": "ckpt/asr_back.mlx.json", "size_bytes": 25, "sha256": "2" * 64},
            {"path": "ckpt/qwen3_asr_llm.f16.gguf", "size_bytes": 26, "sha256": "3" * 64},
            {"path": "LICENSE", "size_bytes": 27, "sha256": "4" * 64},
        ],
    )
    monkeypatch.setattr(apple, "is_arm64_mac", lambda: True)
    monkeypatch.setattr(sdk, "recommended", lambda model: pin)
    payload = {
        "apple_silicon": [reg],
        "assets": [
            dict(path=f"qwen_asr/{name}")
            for name in (
                "qwen3_asr_encoder_frontend.fp16.onnx",
                "qwen3_asr_encoder_backend.fp16.onnx",
                "qwen3_asr_llm.f16.gguf",
                "silero_vad.onnx",
            )
        ],
    }
    resolved = apple.realtime_manifest(payload)
    assert apple.realtime_manifest(resolved) == resolved
    paths = [row["path"] for row in resolved["assets"]]
    assert paths.count("qwen_asr/qwen3_asr_llm.f16.gguf") == 1
    assert "qwen_asr/silero_vad.onnx" in paths
    assert "qwen_asr/asr_front.mlx.json" in paths
    assert "qwen_asr/LICENSE" in paths
    assert not any(s.endswith("fp16.onnx") for s in paths)
    assert payload["assets"][0]["path"].endswith("frontend.fp16.onnx")
    assert "Revision=" + "a" * 40 in resolved["assets"][-1]["urls"][0]
    with pytest.raises(ValueError):
        apple.realtime_manifest(dict(payload, apple_silicon=[dict(reg, revision="c" * 40)]))
    monkeypatch.setattr(apple, "is_arm64_mac", lambda: False)
    assert apple.realtime_manifest(payload) is payload


def test_catalog_can_force_universal_on_a_native_mac(monkeypatch):
    from companion.core.voice_setup_assets import read_model_catalog
    from companion.runtime_assets import apple
    from streamvox.assets import apple as sdk
    import pathlib

    monkeypatch.setattr(apple, "is_arm64_mac", lambda: True)
    monkeypatch.setattr(sdk, "SDK_VERSION", "3.1.0")
    monkeypatch.setattr(sdk, "detect", lambda: sdk.Device("M5", 16384, 12000, 8000, True))
    catalog = pathlib.Path(__file__).resolve().parents[3] / "installer/model-catalog.json"
    old = read_model_catalog(catalog, universal=True)
    current = read_model_catalog(catalog)
    assert set(old) == set(current)
    assert current["voxcpm2-gguf"]["repository"] == "ChengHee/StreamVox-VoxCPM2-Apple"
    assert old["voxcpm2-gguf"]["repository"] == "ChengHee/voxcpm2-gguf"


def test_packaged_fire_red_graph_never_rewrites_the_user_model(monkeypatch, tmp_path):
    import hashlib
    from companion.audio.apple import text_eou
    import pytest

    model = tmp_path / "sample.onnx"
    model.write_bytes(b"retained")
    graph = b"offline"
    monkeypatch.setitem(text_eou._DIGESTS, model.name, hashlib.sha256(model.read_bytes()).hexdigest())
    monkeypatch.setitem(text_eou._GRAPH_DIGESTS, model.name, hashlib.sha256(graph).hexdigest())
    monkeypatch.setenv("NEARMATE_PACKAGED", "1")
    monkeypatch.setattr(
        text_eou, "_sme_graph", lambda _: pytest.fail("unexpected transform in packaged runtime")
    )
    assert text_eou.load_sme_graph(model) is None
    model.with_suffix(".sme.pb").write_bytes(graph)
    assert text_eou.load_sme_graph(model) == graph
    model.with_suffix(".sme.pb").write_bytes(b"changed")
    assert text_eou.load_sme_graph(model) is None
    model.with_suffix(".sme.pb").write_bytes(graph)
    model.write_bytes(b"other")
    assert text_eou.load_sme_graph(model) is None
