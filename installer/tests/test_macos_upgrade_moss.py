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
