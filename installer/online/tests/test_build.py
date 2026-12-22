"""回归测试使用微型安装文件，不依赖本机的打包目录。"""

import hashlib
import json
from pathlib import Path

import pytest

from installer.online import build


def digest(data):
    return hashlib.sha256(data).hexdigest()


def make_installer(root: Path, profile: str, version: str):
    directory = root / profile
    directory.mkdir()
    stem = f"NearMate-{profile}-setup"
    files = []
    for suffix in (".exe", "-1.bin", "-2.bin"):
        name = stem + suffix
        data = name.encode()
        (directory / name).write_bytes(data)
        files.append(dict(name=name, bytes=len(data), sha256=digest(data)))
    (directory / "README.txt").write_text(f"NearMate {version} Windows x64")
    (directory / "dependencies.json").write_text("[]")
    (directory / "SHA256SUMS.txt").write_text("".join(
        f"{item['sha256']}  {item['name']}\n" for item in files
    ))
    report = dict(
        version=version, profile=profile, status="passed", failures=[], artifacts=files,
        contiguous_bin_count=2, total_bytes=sum(item["bytes"] for item in files),
        uninstall_checked=True, runtime_checked=True
    )
    (root / f"{profile}-installer-verification.json").write_text(json.dumps(report))


@pytest.mark.parametrize("length,count", [(32, 2), (33, 3), (3, 1)])
def test_mac_exact_boundaries_and_full_hash(tmp_path, length, count):
    image = tmp_path / "NearMate-v0.4.0-macos-arm64.dmg"
    payload = bytes(range(length))
    image.write_bytes(payload)
    image.with_suffix(".dmg.sha256").write_text(f"{digest(payload)}  {image.name}\n")
    output = tmp_path / "assets"
    output.mkdir()
    manifest = build.split_image(image, output, "0.4.0", part_bytes=16)
    assert manifest["image"] == dict(name=image.name, bytes=length, sha256=digest(payload))
    assert len(manifest["macos"]) == count
    recovered = bytearray()
    for index, part in enumerate(manifest["macos"], 1):
        assert part["name"] == f"{image.name}.{index:03d}"
        block = (output / part["name"]).read_bytes()
        assert 0 < part["bytes"] == len(block) <= 16
        assert part["sha256"] == digest(block)
        recovered.extend(block)
    assert recovered == payload
    with pytest.raises(FileExistsError):
        build.split_image(image, output, "0.4.0", part_bytes=16)


def test_reject_wrong_version_and_damaged_mac(tmp_path):
    image = tmp_path / "NearMate-v0.4.0-macos-arm64.dmg"
    image.write_bytes(b"damaged")
    image.with_suffix(".dmg.sha256").write_text(f"{digest(b'original')}  {image.name}")
    for version in ("0.4.0", "0.3.0"):
        with pytest.raises(ValueError):
            build.split_image(image, tmp_path, version)
    assert not list(tmp_path.glob("*.001"))


def test_windows_exact_assets_only(tmp_path):
    for profile in ("cuda", "universal"):
        make_installer(tmp_path, profile, "0.4.0")
    output = tmp_path / "assets"
    output.mkdir()
    manifest = build.stage_windows(tmp_path, tmp_path, output, "0.4.0")
    assert sorted(manifest) == ["cuda", "universal", "version"]
    assert manifest["version"] == "0.4.0"
    assert len(list(output.iterdir())) == 6
    for profile in ("cuda", "universal"):
        assert len(manifest[profile]) == 3
        for item in manifest[profile]:
            assert item["name"].startswith(f"NearMate-{profile}-setup")
            assert digest((output / item["name"]).read_bytes()) == item["sha256"]


@pytest.mark.parametrize("fault", ["version", "missing", "tamper", "extra", "uninstall", "mixed"])
def test_reject_wrong_or_incomplete_installation(tmp_path, fault):
    for profile in ("cuda", "universal"):
        make_installer(tmp_path, profile, "0.4.0")
    directory = tmp_path / "cuda"
    path = directory / "NearMate-cuda-setup-2.bin"
    record = tmp_path / "cuda-installer-verification.json"
    if fault == "version":
        record.write_text(record.read_text().replace("0.4.0", "0.3.0"))
    if fault == "missing":
        path.unlink()
    if fault == "tamper":
        path.write_bytes(b"\0" * path.stat().st_size)
    if fault == "extra":
        (directory / "private.txt").write_text("secret")
    if fault == "uninstall":
        record.write_text(record.read_text().replace('"uninstall_checked": true', '"uninstall_checked": false'))
    if fault == "mixed":
        (directory / "README.txt").write_text("NearMate 0.3.0 Windows x64")
    output = tmp_path / "assets"
    output.mkdir()
    with pytest.raises(ValueError):
        build.stage_windows(tmp_path, tmp_path, output, "0.4.0")
