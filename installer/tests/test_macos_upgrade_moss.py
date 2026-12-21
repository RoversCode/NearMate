"""旧 ONNX 安装升级时，只有已核验的 MOSS 增量可以进入用户目录。"""

import hashlib
from pathlib import Path

import pytest

from installer.macos import prepare_voices


def fixture_file(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def upgrade(tmp_path, monkeypatch):
    name = "moss-tts-nano-onnx"
    source, dest = tmp_path / "src", tmp_path / "dest"
    manifest = fixture_file(source / name / "manifest.json", b"new")
    old = fixture_file(dest / name / "manifest.json", b"old")
    monkeypatch.setattr(prepare_voices, "OLD_MOSS_MANIFEST", old)
    files = []
    for file in ("ckpt/audio.onnx", "ckpt/gguf/global.gguf", "ckpt/gguf/local.gguf"):
        digest = fixture_file(source / name / file, b"asset")
        files.append({"path": file, "size_bytes": 5, "sha256": digest})
    fixture_file(dest / name / "ckpt/audio.onnx", b"asset")
    fixture_file(dest / name / "private.dat", b"mine")
    return source, dest, {"model_id": name, "files": files, "manifest_sha256": manifest}


def test_upgrade_keeps_original_assets_and_can_be_repeated(upgrade):
    source, dest, model = upgrade
    target = dest / model["model_id"]
    base = target / "ckpt/audio.onnx"
    inode = base.stat().st_ino
    prepare_voices.install(source, dest, model)
    assert prepare_voices.verified(dest, model)
    assert base.stat().st_ino == inode and (target / "private.dat").read_bytes() == b"mine"
    assert (target / "manifest.v2.json").read_bytes() == b"old"
    prepare_voices.install(source, dest, model)


@pytest.mark.parametrize("path", ["manifest.json", "ckpt/audio.onnx", "ckpt/gguf/global.gguf"])
def test_upgrade_rejects_unrecognized_or_damaged_files(upgrade, path):
    source, dest, model = upgrade
    target = dest / model["model_id"]
    fixture_file(target / path, b"unrecognized")
    with pytest.raises(ValueError):
        prepare_voices.install(source, dest, model)
    assert (target / path).read_bytes() == b"unrecognized"
    assert not (target / "ckpt/gguf/local.gguf").exists()
    assert (target / "manifest.json").read_bytes() == (b"unrecognized" if path == "manifest.json" else b"old")


def test_mac_snapshot_uses_sdk_version_and_nested_model_terms(tmp_path, monkeypatch):
    """不要求上游把独立的模型条款改名为 LICENSE，也不带入转换机器的数据。"""
    from streamvox.assets import apple

    name = "breeze-tts-2-gguf"
    source, dest = tmp_path / "src", tmp_path / "dest"
    files = []
    for file in ("ckpt/model.safetensors", "MODEL_LICENSE", "NOTICE", "third_party/Qwen/LICENSE"):
        digest = fixture_file(source / name / file, b"asset")
        files.append({"path": file, "size_bytes": 5, "sha256": digest})
    import json

    body = json.dumps({"model": name, "assets": files[:1], "sources": ["local"]}).encode()
    pin = {
        "model_id": name,
        "files": files,
        "format": "streamvox.apple.1",
        "size_bytes": 20,
        "min_sdk": "3.1.0",
        "revision": "3" * 40,
        "repository": "test/Dual-Apple",
        "manifest_sha256": fixture_file(source / name / "manifest.json", body),
    }
    fixture_file(source / name / "private.wav", b"private")
    monkeypatch.setattr(apple, "catalog", lambda: {name: pin})
    monkeypatch.setattr(apple, "SDK_VERSION", "3.1.0")
    prepare_voices.install(source, dest, pin)
    assert prepare_voices.verified(dest, pin)
    assert not (dest / name / "private.wav").exists()
    assert (dest / name / "third_party/Qwen/LICENSE").read_bytes() == b"asset"
    assert not (dest / name / "MODEL_LICENSE").samefile(source / name / "MODEL_LICENSE")


@pytest.mark.parametrize("available", ["installed", "source", "missing"])
def test_apple_install_uses_one_verified_copy_or_downloads_to_destination(tmp_path, monkeypatch, available):
    """构建 Mac 安装版时避免先下载到源码树再安装。允许已经安装的用户直接离线验证。"""
    import sys

    pin = {"model_id": "test-apple", "size_bytes": 1024, "format": "streamvox.apple.1"}
    source, installed = tmp_path / "src", tmp_path / "installed"
    calls = []
    monkeypatch.setattr(sys, "argv", ["prepare_voices.py", "--install"] + ([] if available == "missing" else ["--verify-only"]))
    monkeypatch.setattr(prepare_voices, "sys", type("OS", (), {"platform": "darwin"}))
    monkeypatch.setattr(prepare_voices, "SOURCE", source)
    monkeypatch.setattr(prepare_voices, "INSTALLED", installed)
    monkeypatch.setattr(prepare_voices, "read_model_catalog", lambda path: {pin["model_id"]: pin})
    monkeypatch.setattr(prepare_voices, "verified", lambda path, model: path == {"installed": installed, "source": source}.get(available))
    monkeypatch.setattr(prepare_voices, "install", lambda src, dst, model: calls.append(("copy", src, dst)))
    monkeypatch.setattr(prepare_voices, "download_pinned_model_files",
                        lambda job, *a: calls.append(("download", Path(job["model_directory"]))))
    prepare_voices.main()
    assert calls == {"installed": [], "source": [("copy", source, installed)], "missing": [("download", installed)]}[available]
    assert not source.exists()
