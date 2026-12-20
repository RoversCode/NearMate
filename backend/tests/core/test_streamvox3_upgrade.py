"""测量正式环境的设备路由、模型版本和已确认音色的平滑升级。"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from companion.audio.providers.tts_provider import StreamVoxProviderConfig, StreamVoxTtsProvider
from companion.core.streamvox_runtime_config import PreparedStreamVoxVoice

ROOT = Path(__file__).resolve().parents[3]
MOSS = "moss-tts-nano-onnx"


def test_catalog_includes_all_moss_gpu_assets():
    catalog = json.loads((ROOT / "installer/model-catalog.json").read_text())
    pin = next(x for x in catalog["models"] if x["model_id"] == MOSS)
    assert {f["path"] for f in pin["files"] if f["path"].startswith("ckpt/gguf/")} == {
        "ckpt/gguf/global.gguf", "ckpt/gguf/local.gguf",
        "ckpt/gguf/moss_embeddings_and_heads.safetensors", "ckpt/gguf/moss_gguf_meta.json",
    }
    assert sum(x["size_bytes"] for x in pin["files"]) == pin["size_bytes"]
    manifest = json.loads((ROOT / "installer/runtime-manifest.json").read_text())
    assert pin["manifest_sha256"] in json.dumps(manifest) and pin["revision"] in json.dumps(manifest)


def _engine():
    return SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=48000), sample_rate=48000,
        actual_backends={"llama": "metal", "onnx": "cpu", "onnx_sessions": {}},
        runtime_info=SimpleNamespace(metadata={"engine_mode": "gguf"}),
        create_voice=Mock(), preload_voice=Mock(), shutdown=Mock(), list_voices=Mock(return_value=["star"]),
    )


def _confirmed(tmp_path, monkeypatch, engine):
    import streamvox

    model = tmp_path / MOSS
    model.mkdir()
    (model / "manifest.json").write_text("{}")
    folder = tmp_path / "voice"
    folder.mkdir()
    (folder / "reference.wav").write_bytes(b"reference")
    config = StreamVoxProviderConfig(
        model=MOSS, role_name="star", device="gpu", llama_backend="metal", onnx_provider="cpu",
        model_directory=model, voice_directory=folder, execution_config_path=tmp_path / "config",
        voice_setup_path=tmp_path / "setup",
    )
    prepared = PreparedStreamVoxVoice(MOSS, "star", model, folder, "cpu", "metal", {
        "prompt_text": "你好", "reference_audio": "unused.wav",
        "reference_audio_sha256": hashlib.sha256(b"reference").hexdigest(),
    })
    monkeypatch.setattr("companion.audio.providers.tts_provider.read_prepared_streamvox_voice", lambda **kw: prepared)
    create = Mock(return_value=engine)
    monkeypatch.setattr(streamvox, "TTSEngine", create)
    return config, create


def test_metal_selection_is_gpu_even_with_onnx_codec(tmp_path, monkeypatch):
    engine = _engine()
    config, create = _confirmed(tmp_path, monkeypatch, engine)
    provider = StreamVoxTtsProvider(config=config)
    assert create.call_args.kwargs["device"] == "gpu"
    assert create.call_args.kwargs["voice_store_dir"] == config.voice_directory / "voices"
    assert provider.runtime_state()["actual_backends"]["llama"] == "metal"
    engine.create_voice.assert_not_called()


def test_moss_refuses_silent_downgrade(tmp_path, monkeypatch):
    engine = _engine()
    engine.runtime_info.metadata["engine_mode"] = "onnx"
    engine.actual_backends.pop("llama")
    config, _ = _confirmed(tmp_path, monkeypatch, engine)
    with pytest.raises(RuntimeError, match="GGUF"):
        StreamVoxTtsProvider(config=config)
    engine.shutdown.assert_called_once()


def test_rebuild_from_old_confirmed_reference_once(tmp_path, monkeypatch):
    engine = _engine()
    config, _ = _confirmed(tmp_path, monkeypatch, engine)
    roles = []
    engine.list_voices.side_effect = lambda: list(roles)
    engine.create_voice.side_effect = lambda voice_id, **kw: roles.append(voice_id)
    StreamVoxTtsProvider(config=config)
    StreamVoxTtsProvider(config=config)
    engine.create_voice.assert_called_once_with(
        "star", audio_path=str(config.voice_directory / "reference.wav"), prompt_text="你好", persist=True,
    )


def test_never_rebuild_from_changed_reference(tmp_path, monkeypatch):
    engine = _engine()
    engine.list_voices.return_value = []
    config, _ = _confirmed(tmp_path, monkeypatch, engine)
    (config.voice_directory / "reference.wav").write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="参考"):
        StreamVoxTtsProvider(config=config)
    engine.create_voice.assert_not_called()
    engine.shutdown.assert_called_once()


@pytest.mark.parametrize(
    "arrival_ms, expected",
    [
        ([19, 45, 100, 158, 215], 1),
        ([31, 84, 256, 426, 644], 2),
        ([36, 85, 330, 442, 692], 3),
        ([92, 197, 472, 605, 867], 3),
    ],
)
def test_moss_metal_continuous_start(monkeypatch, arrival_ms, expected):
    """重放 M5 上 1、2、4 帧过渡时序。保留每个采样点，空闲时首包立即交付。"""
    import sys
    import numpy as np
    from companion.audio.providers import tts_provider

    monkeypatch.setattr(sys, "platform", "darwin")
    clock = [0.0]
    blocks = [np.full(n * 3840, (i + 1) / 8, np.float32) for i, n in enumerate([1, 2, 4, 4, 4])]
    received = []

    def stream(*args, **kwargs):
        for block, at in zip(blocks, arrival_ms, strict=True):
            clock[0] = at / 1000
            received.append(at)
            yield block

    engine = _engine()
    engine.stream = stream
    provider = StreamVoxTtsProvider(
        engine=engine, role_name="star",
        config=StreamVoxProviderConfig(model=MOSS, device="gpu", llama_backend="metal"),
    )
    monkeypatch.setattr(tts_provider, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    chunks = iter(provider.stream_segment("你好，我在听。", "reply"))
    start = available = None
    for i, chunk in enumerate(chunks):
        if chunk.is_final:
            assert i == len(blocks)
            break
        if i == 0:
            assert len(received) == expected
            start, available = clock[0], 0.0
        assert clock[0] <= start + available
        assert chunk.pcm16 == tts_provider._float_audio_to_pcm16(blocks[i])
        available += len(chunk.pcm16) / (2 * chunk.sample_rate)
    else:
        pytest.fail("缺少结束标记")


def test_streamvox3_uses_first_chunk_cost_without_prefill():
    from companion.audio.providers.tts_provider import _initial_decode_rtf

    engine = SimpleNamespace(last_telemetry=SimpleNamespace(first_chunk_ms=250.0, prefill_ms=70.0))
    assert _initial_decode_rtf(engine, 200.0) == pytest.approx(0.9)
    assert _initial_decode_rtf(SimpleNamespace(), 200.0) == 0
