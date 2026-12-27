"""The Mac realtime variant shares the original voice format, never its install identity."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from companion.audio.providers.tts_provider import (
    StreamVoxProviderConfig,
    _MacPlaybackStart,
)
from companion.audio.streamvox_inference_options import (
    normalize_streamvox_inference_options,
)
from companion.audio.streamvox_models import resolve_streamvox_model_profile
from companion.character_cards.models import VoiceBindingSection
from companion.core.settings import Settings
from companion.core.streamvox_runtime_config import read_prepared_streamvox_voice
from companion.core.tts_setup_service import TtsSetupService
from companion.core.voice_setup_assets import read_model_catalog
from companion.prompt.streamvox_capabilities import create_streamvox_tag_sanitizer
from companion.runtime_assets import apple

RT = "breeze-tts-2-realtime-apple"
ORIGINAL = "breeze-tts-2-gguf"
HASH = "44f03fa38b74432855b59e3e3564560aeb942faa86f9b3de5d1034dfe3a27477"
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def mac(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from companion.core import runtime_profile
    import streamvox
    from streamvox.assets import apple as sdk

    monkeypatch.setattr(
        runtime_profile, "platform", SimpleNamespace(machine=lambda: "arm64")
    )
    monkeypatch.setattr(
        streamvox,
        "list_model_variants",
        lambda _: {"original": ORIGINAL, "realtime": RT},
        raising=False,
    )
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "macos")
    monkeypatch.setattr(apple, "is_arm64_mac", lambda: True)
    monkeypatch.setattr(
        sdk, "detect", lambda: sdk.Device("Apple M5", 16384, 12000, 7100, True)
    )
    catalog = json.loads((ROOT / "installer/model-catalog.json").read_bytes())
    base = sdk.catalog()[ORIGINAL]
    entry = dict(
        model_id=RT,
        repository="ChengHee/StreamVox-24k-Realtime-Apple",
        revision="a" * 40,
        manifest_sha256=HASH,
    )
    catalog["apple_silicon"] = [
        x for x in catalog["apple_silicon"] if x["model_id"] != RT
    ] + [entry]
    monkeypatch.setattr(
        sdk,
        "recommended",
        lambda name: {RT: {**base, **entry}, ORIGINAL: base}.get(name),
    )
    file = tmp_path / "model-catalog.json"
    file.write_text(json.dumps(catalog))
    return file


def _service(root):
    settings = Settings(
        bootstrap_db_path=str(root / "test.sqlite3"),
        user_settings_path=str(root / "settings.json"),
        character_cards_dir=str(root / "cards"),
        streamvox_model_dir=str(root / "models"),
        voice_setup_path=str(root / "voice.json"),
        execution_config_path=str(root / "execution.json"),
        model_catalog_path=str(root / "model-catalog.json"),
    )
    return TtsSetupService(
        settings=settings, active_card_provider=lambda: None, save_card=lambda _: None
    )


def test_default_is_only_recommended_for_a_compatible_mac(mac, tmp_path, monkeypatch):
    assert RT not in read_model_catalog(mac, universal=True)
    assert set(read_model_catalog(mac)) == set(
        read_model_catalog(mac, universal=True)
    ) | {RT}
    service = _service(tmp_path)
    try:
        fresh = service.catalog_payload()
        assert fresh["configured_model"] is None
        assert [r["model_id"] for r in fresh["models"] if r.get("is_default")] == [RT]
        first, second = fresh["models"][:2]
        assert first["model_id"] == RT and second["model_id"] == ORIGINAL
        assert first["realtime"]["supported"] and not second["realtime"]["supported"]
        assert not first["is_current"]
        service._state = {
            "phase": "ready",
            "model_id": ORIGINAL,
            "confirmed_context_fingerprint": "f" * 64,
        }
        old = service.catalog_payload()
        assert old["configured_model"] == ORIGINAL
        assert [r["model_id"] for r in old["models"] if r["is_current"]] == [ORIGINAL]
    finally:
        service.shutdown()
    assert (
        StreamVoxProviderConfig().model == VoiceBindingSection().streamvox_model == RT
    )
    assert VoiceBindingSection(streamvox_model=ORIGINAL).streamvox_model == ORIGINAL
    monkeypatch.setattr(apple, "is_arm64_mac", lambda: False)
    assert RT not in read_model_catalog(mac)
    assert (
        StreamVoxProviderConfig().model
        == VoiceBindingSection().streamvox_model
        == "qwen3-tts-clone-0.6b-gguf"
    )


def test_realtime_cannot_be_advertised_as_cross_platform(mac):
    obj = json.loads(mac.read_bytes())
    obj["models"].append({**obj["models"][-1], "model_id": RT})
    mac.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        read_model_catalog(mac, universal=True)


def test_breeze_controls_and_sanitizing_are_shared_but_generations_are_distinct():
    profile = resolve_streamvox_model_profile(RT)
    assert (profile.family, profile.model, profile.force_remaining_digits) == (
        "breeze",
        RT,
        True,
    )
    options = {
        "instruction": "温和地朗读。",
        "cfg_scale": 1.2,
        "temperature": 0.8,
        "first_chunk_frames": 1,
        "chunk_frames": 1,
    }
    assert normalize_streamvox_inference_options(
        RT, options
    ) == normalize_streamvox_inference_options(ORIGINAL, options)
    assert (
        create_streamvox_tag_sanitizer(RT).sanitize_sentence("[笑] 好的[不存在]。")
        == "[笑] 好的。"
    )


def test_real_time_first_frame_releases_under_normal_load_but_holds_under_contention():
    policy = _MacPlaybackStart(
        model=RT,
        text_length=25,
        first_ms=80,
        initial_rtf=0.52,
        previous_rtf=0.65,
        startup_ms=105,
        estimated_ms=5200,
    )
    assert not policy.must_hold(0)
    assert replace(policy, previous_deficit_ms=92).must_hold(0)
    assert replace(policy, previous_rtf=1.2).must_hold(0)
    assert replace(policy, initial_rtf=1.3).must_hold(0)
    assert replace(policy, model=ORIGINAL).must_hold(0)


@pytest.mark.parametrize(
    "mode,variant,ok",
    [("realtime-v1", RT, True), ("bf16", None, False), ("realtime-v1", "other", False)],
)
def test_prepared_model_verifies_variant_and_base_family(
    mac, tmp_path, mode, variant, ok
):
    root = tmp_path / "models"
    folder = root / RT
    folder.mkdir(parents=True)
    manifest = json.dumps(
        {"model": ORIGINAL, "apple": {"mode": mode, "variant": variant}}
    ).encode()
    (folder / "manifest.json").write_bytes(manifest)
    selection = {"onnx_provider": "cpu", "llama_backend": "metal"}
    context = {
        "model_id": RT,
        "role_name": "test",
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        "execution": selection,
    }
    fp = hashlib.sha256(
        json.dumps(context, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    context["fingerprint"] = fp
    (tmp_path / "voices" / fp).mkdir(parents=True)
    setup = tmp_path / "voice.json"
    execution = tmp_path / "execution.json"
    setup.write_text(
        json.dumps(
            dict(
                schema_version=2,
                phase="ready",
                is_ready=True,
                model_id=RT,
                role_name="test",
                context=context,
            )
        )
    )
    execution.write_text(
        json.dumps(
            dict(schema_version=1, model_directory=str(root), selection=selection)
        )
    )

    def read():
        return read_prepared_streamvox_voice(
            execution_config_path=execution,
            voice_setup_path=setup,
            model=RT,
            role_name="test",
        )

    if ok:
        assert read().model_directory == folder
    else:
        with pytest.raises(RuntimeError, match="模型清单"):
            read()


def test_missing_specialized_backend_is_not_silently_recorded_as_realtime():
    from types import SimpleNamespace

    from companion.audio.streamvox_engine import check_realtime_backend

    engine = SimpleNamespace(
        model_id=RT,
        runtime_info=SimpleNamespace(metadata={"variant": RT}),
        actual_backends={"mlx": ["backbone", "depth", "text_encoder", "vocoder"]},
    )
    check_realtime_backend(engine, RT, "metal")
    check_realtime_backend(object(), ORIGINAL, None)
    with pytest.raises(RuntimeError):
        check_realtime_backend(engine, RT, "cpu")
    engine.actual_backends["mlx"].remove("backbone")
    with pytest.raises(RuntimeError):
        check_realtime_backend(engine, RT, "metal")
    engine.actual_backends["mlx"].append("backbone")
    engine.runtime_info.metadata.clear()
    with pytest.raises(RuntimeError):
        check_realtime_backend(engine, RT, "metal")


def test_windows_declaration_does_not_gain_a_mac_only_id(mac):
    from companion.core.voice_setup_assets import MODEL_NAMES
    from installer.verify_backend_startup import _EXPECTED_TTS_MODELS

    assert (
        set(MODEL_NAMES)
        == _EXPECTED_TTS_MODELS
        == set(read_model_catalog(mac, universal=True))
    )
    assert RT not in MODEL_NAMES


def test_realtime_examples_share_existing_directed_speech_when_variant_is_absent():
    from types import SimpleNamespace

    from companion.prompt.streamvox_examples import _select_example_scenarios

    example = SimpleNamespace(expected_tool=None)
    generic = SimpleNamespace(expected_tool=None)
    options = SimpleNamespace(
        models={ORIGINAL: SimpleNamespace(items=[example])},
        generic=SimpleNamespace(items=[generic]),
    )
    card = SimpleNamespace(voiceprint=SimpleNamespace(streamvox_examples=options))
    assert _select_example_scenarios(card, RT, SimpleNamespace())[0] is example


def test_reference_timings_use_playout_not_just_raw_generation(monkeypatch):
    from types import SimpleNamespace
    from companion.audio.apple import conversation as c

    monkeypatch.setattr(c, "_recent", {})
    value = c.assessment(
        {"model_id": RT, "manifest_sha256": HASH, "format": "streamvox.apple.1"},
        device=SimpleNamespace(name="Apple M5", total_mib=16384, available_mib=12000),
    )
    assert value["supported"] and value["samples"] == 36
    assert value["hot_packet_ms"] == 89 and value["onset_ms"] == 110
    assert value["rtf"] == 0.7125 and not value["interruptions"]


def test_published_variant_has_an_independent_immutable_revision_and_legal_files():
    from streamvox.assets.apple import catalog

    published = json.loads((ROOT / "installer/model-catalog.json").read_bytes())
    assert RT not in {row["model_id"] for row in published["models"]}
    pins = [row for row in published["apple_silicon"] if row["model_id"] == RT]
    assert len(pins) == 1
    release = pins[0]
    assert release["manifest_sha256"] == HASH
    assert release["repository"] == "ChengHee/StreamVox-24k-Realtime-Apple"
    # Windows uses the universal SDK with six voice families.
    import platform
    import sys

    if sys.platform != "darwin" or platform.machine() != "arm64":
        return
    native = catalog()[RT]
    assert all(
        native[k] == release[k]
        for k in ("model_id", "repository", "revision", "manifest_sha256")
    )
    assert native["revision"] != catalog()[ORIGINAL]["revision"]
    assert native["size_bytes"] == sum(r["size_bytes"] for r in native["files"])
    assert native["size_bytes"] < catalog()[ORIGINAL]["size_bytes"]
    assert {"MODEL_LICENSE", "NOTICE", "third_party/Qwen/LICENSE"} <= {
        r["path"] for r in native["files"]
    }


def test_both_versions_have_comparable_fresh_release_measurements(monkeypatch):
    from types import SimpleNamespace
    from companion.audio.apple import conversation as c

    monkeypatch.setattr(c, "_recent", {})
    device = SimpleNamespace(name="Apple M5", total_mib=16384, available_mib=12000)
    old = c.assessment(
        {
            "format": "streamvox.apple.1",
            "manifest_sha256": "d92f479dcc18de20af334fa6c31738dadf8a45584f3255a694c19c59fe1f1287",
        },
        device=device,
    )
    live = c.assessment(
        {"format": "streamvox.apple.1", "manifest_sha256": HASH}, device=device
    )
    assert old["samples"] == live["samples"] == 36
    assert live["onset_ms"] < old["onset_ms"] and live["rtf"] < 1 < old["rtf"]


@pytest.mark.parametrize(
    "capability",
    [None, lambda _: {"original": ORIGINAL}, lambda _: {"realtime": "bad-id"}],
)
def test_legacy_sdk_cannot_select_a_variant_from_catalog_metadata_alone(
    mac, monkeypatch, capability
):
    import streamvox
    from companion.audio.streamvox_models import (
        default_streamvox_model,
        STANDARD_DEFAULT,
    )

    monkeypatch.setattr(streamvox, "list_model_variants", capability, raising=False)
    assert default_streamvox_model() == STANDARD_DEFAULT
    assert VoiceBindingSection(streamvox_model=ORIGINAL).streamvox_model == ORIGINAL
