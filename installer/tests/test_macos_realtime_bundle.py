"""Verify the SDK and product pins even on builders without an Apple GPU."""

import hashlib
import json
from pathlib import Path
import tomllib
import zipfile

import pytest

from installer import verify_native_audio_runtime as probe

ROOT = Path(__file__).resolve().parents[2]
RT = "breeze-tts-2-realtime-apple"
ORIGINAL = "breeze-tts-2-gguf"


def test_bundle_requires_the_matching_mac_sdk_and_keeps_the_original():
    with (ROOT / "pyproject.toml").open("rb") as f:
        sources = tomllib.load(f)["tool"]["uv"]["sources"]["streamvox"]
    (source,) = (s for s in sources if "arm64" in s["marker"] and "==" in s["marker"])
    relative = source["path"]
    wheel = ROOT / relative
    assert wheel.parent == ROOT / "installer/macos/vendor"
    with (ROOT / "uv.lock").open("rb") as f:
        packages = tomllib.load(f)["package"]
    (package,) = (
        p
        for p in packages
        if p["name"] == "streamvox" and p["source"].get("path") == relative
    )
    assert package["wheels"] == [
        {
            "filename": wheel.name,
            "hash": "sha256:" + hashlib.sha256(wheel.read_bytes()).hexdigest(),
        }
    ]
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        assert not any(n.endswith((".gguf", ".safetensors", ".wav")) for n in names)
        (prefix,) = (
            n.removesuffix("streamvox/engine.py")
            for n in names
            if n.endswith("streamvox/engine.py")
        )
        for module in (
            "variants.py",
            "breeze_realtime/affine.py",
            "breeze_realtime/runtime.py",
            "breeze_realtime/depth.py",
        ):
            assert prefix + "streamvox/" + module in names
        embedded = json.loads(
            archive.read(prefix + "streamvox/assets/apple-models.json")
        )
    native = {m["model_id"]: m for m in embedded["models"]}
    product = json.loads((ROOT / "installer/model-catalog.json").read_bytes())
    assert RT in native and ORIGINAL in native
    assert not any(m["model_id"] == RT for m in product["models"])
    for entry in product["apple_silicon"]:
        assert all(native[entry["model_id"]][k] == v for k, v in entry.items())


def test_runtime_probe_requires_the_requested_variant_only_when_it_is_listed(
    monkeypatch,
):
    import streamvox

    monkeypatch.setattr(
        streamvox,
        "list_model_variants",
        lambda _: {"original": ORIGINAL},
        raising=False,
    )
    assert probe.voice_model_evidence({ORIGINAL: {}})["model_ids"] == [ORIGINAL]
    with pytest.raises(RuntimeError, match="StreamVox"):
        probe.voice_model_evidence({ORIGINAL: {}, RT: {}})
    monkeypatch.setattr(
        streamvox,
        "list_model_variants",
        lambda _: {"original": ORIGINAL, "realtime": RT},
    )
    evidence = probe.voice_model_evidence({ORIGINAL: {}, RT: {}})
    assert RT in evidence["declared_model_ids"]
    assert RT in evidence["model_ids"]
