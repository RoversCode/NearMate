"""用已经验收的安装文件构建带固定摘要的在线安装入口，不联网、不发布。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile

from installer.package_download_archives import (
    GITHUB_ASSET_LIMIT_BYTES,
    hash_file,
    load_verified_installer,
)
from installer.online.models import mac_components, windows_components

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
VERSION = json.loads((REPO / "package.json").read_text(encoding="utf-8"))["version"]
CHUNK = 4 * 1024**2
PART_BYTES = 1280 * 1024**2


def split_image(image: Path, assets: Path, version: str, part_bytes: int = PART_BYTES) -> dict:
    if image.name != f"NearMate-v{version}-macos-arm64.dmg" or image.is_symlink():
        raise ValueError("镜像版本或名称不正确")
    size = image.stat().st_size
    if not size or not 0 < part_bytes < GITHUB_ASSET_LIMIT_BYTES:
        raise ValueError("镜像或分卷大小无效")
    expected = image.with_suffix(".dmg.sha256").read_text(encoding="utf-8").strip()
    digest = hash_file(image)
    if expected != f"{digest}  {image.name}":
        raise ValueError("完整镜像与验收摘要不一致")
    parts = []
    entire = hashlib.sha256()
    with image.open("rb") as source:
        for offset in range(0, size, part_bytes):
            target = assets / f"{image.name}.{len(parts) + 1:03d}"
            length = remaining = min(size - offset, part_bytes)
            sha = hashlib.sha256()
            with target.open("xb") as dest:
                while remaining:
                    block = source.read(min(remaining, CHUNK))
                    if not block:
                        raise ValueError("切分时镜像被截断")
                    dest.write(block)
                    sha.update(block)
                    entire.update(block)
                    remaining -= len(block)
            parts.append(dict(name=target.name, bytes=length, sha256=sha.hexdigest()))
        if source.read(1) or entire.hexdigest() != digest:
            raise ValueError("切分时镜像发生了变化")
    return dict(version=version, macos=parts, image=dict(name=image.name, bytes=size, sha256=digest))


def stage_windows(installers: Path, verification: Path, assets: Path, version: str) -> dict:
    result = {"version": version}
    for profile in ("universal", "cuda"):
        sources, records = load_verified_installer(installers, verification, profile)
        report = json.loads(
            (verification / f"{profile}-installer-verification.json").read_text(encoding="utf-8-sig")
        )
        if report.get("version") != version or not sources["README.txt"].read_text(
            encoding="utf-8-sig"
        ).startswith(f"NearMate {version} Windows x64"):
            raise ValueError(f"{profile} 的验收版本不正确")
        if report.get("uninstall_checked") is not True or report.get("runtime_checked") is not True:
            raise ValueError(f"{profile} 未完成安装、运行和卸载验证")
        result[profile] = []
        # 先下载分卷，最后才准备可执行文件。说明、依赖列表和原始日志不进入上传目录。
        for name, source in sources.items():
            if source.suffix not in (".exe", ".bin"):
                continue
            if records[name]["bytes"] >= GITHUB_ASSET_LIMIT_BYTES:
                raise ValueError(f"{name} 超过单附件大小限制")
            target = assets / name
            with source.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)
            if hash_file(target) != records[name]["sha256"]:
                raise ValueError(f"{name} 复制后校验失败")
            result[profile].append(dict(name=name, **records[name]))
    return result


def run(*command: str | Path):
    subprocess.run(command, check=True)


def mac_payload(image: Path, assets: Path) -> dict:
    # 读取镜像里实际交付的应用，不能用构建机系统版本替代最低系统要求。
    with tempfile.TemporaryDirectory(prefix="NearMate mount ") as mount:
        run("/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mount, image)
        try:
            app = Path(mount, "NearMate.app")
            run("/usr/bin/codesign", "--verify", "--strict", "--deep", app)
            with (app / "Contents/Info.plist").open("rb") as source:
                info = plistlib.load(source)
            if info["CFBundleIdentifier"] != "com.nearmate.desktop" or info["CFBundleShortVersionString"] != VERSION:
                raise ValueError("镜像中的应用与目标版本不符")
            minimum = info["LSMinimumSystemVersion"]
            if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", minimum):
                raise ValueError("最低系统版本无效")
            return dict(minimum=minimum, **mac_components(app, assets, VERSION))
        finally:
            run("/usr/bin/hdiutil", "detach", mount)


def build_macos(output: Path, image: Path, assets: Path):
    manifest = split_image(image, assets, VERSION)
    manifest.update(mac_payload(image, assets))
    data = json.dumps(manifest, separators=(",", ":"))
    (output / "manifest.json").write_text(data, encoding="utf-8")
    return compile_macos(output, assets, manifest)


def compile_macos(output: Path, assets: Path, manifest: dict):
    # 清单作为常量编进可执行文件，运行时不读取相邻目录或网上的清单。
    embedded = output / "Embedded.swift"
    embedded.write_text(f'let embeddedManifest = #"{json.dumps(manifest, separators=(",", ":"))}"#\n', encoding="utf-8")
    app = output / "NearMate Installer.app"
    contents = app / "Contents"
    executable = contents / "MacOS" / "NearMate Installer"
    executable.parent.mkdir(parents=True)
    resources = contents / "Resources"
    resources.mkdir()
    # 安装器窗口只用 64 pt 图标。复用品牌文件内的原图，保留到 128 pt 的双倍分辨率。
    with tempfile.TemporaryDirectory() as temp:
        icons = Path(temp) / "NearMate.iconset"
        run("/usr/bin/iconutil", "-c", "iconset", "-o", icons, REPO / "desktop/dist-brand/NearMate.icns")
        for icon in icons.glob("*.png"):
            if not icon.name.startswith(("icon_16x16", "icon_32x32", "icon_128x128")):
                icon.unlink()
        run("/usr/bin/iconutil", "-c", "icns", icons, "-o", resources / "NearMate.icns")
    info = dict(
        CFBundleName="NearMate Installer", CFBundleDisplayName="NearMate 安装器",
        CFBundleIdentifier="com.nearmate.installer", CFBundleExecutable=executable.name,
        CFBundleIconFile="NearMate", CFBundlePackageType="APPL",
        CFBundleVersion=VERSION, CFBundleShortVersionString=VERSION,
        LSMinimumSystemVersion=manifest["minimum"], LSFileQuarantineEnabled=True,
        NSHighResolutionCapable=True, NSPrincipalClass="NSApplication",
    )
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    run("/usr/bin/swiftc", "-O", "-whole-module-optimization", "-parse-as-library", "-warnings-as-errors",
        "-target", f"arm64-apple-macosx{manifest['minimum']}", "-o", executable,
        HERE / "macos/Transfer.swift", HERE / "macos/Installer.swift", embedded)
    run("/usr/bin/codesign", "--force", "--sign", "-", "--options", "runtime", app)
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
    entry = assets / f"NearMate-{VERSION}-macOS-arm64.zip"
    run("/usr/bin/ditto", "-c", "-k", "--keepParent", "--norsrc", app, entry)
    return entry


def build_windows(output: Path, installers: Path, verification: Path, assets: Path, components: Path):
    manifest = stage_windows(installers, verification, assets, VERSION)
    manifest.update(windows_components(components, assets))
    resource = output / "manifest.json"
    resource.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
    entry = assets / f"NearMate-{VERSION}-Windows-x64.exe"
    source = HERE / "windows"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    version_source = output / "Version.cs"
    version_source.write_text(f'[assembly: System.Reflection.AssemblyVersion("{VERSION}.0")]')
    run(compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
        "/warnaserror+", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll",
        f"/resource:{resource},manifest.json", f"/win32manifest:{source / 'app.manifest'}",
        f"/win32icon:{REPO / 'desktop/dist-brand/icon.ico'}", f"/out:{entry}",
        source / "Transfer.cs", source / "Installer.cs", version_source)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    platforms = parser.add_subparsers(dest="platform", required=True)
    mac = platforms.add_parser("macos")
    mac.add_argument("--image", type=Path, required=True)
    win = platforms.add_parser("windows")
    win.add_argument("--installers", type=Path, required=True)
    win.add_argument("--verification", type=Path, required=True)
    win.add_argument("--components", type=Path, required=True)
    for platform in (mac, win):
        platform.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", VERSION):
        parser.error("请先设置三段式正式版本号")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    assets = output / "assets"
    assets.mkdir()
    if args.platform == "macos":
        entry = build_macos(output, args.image, assets)
    else:
        entry = build_windows(output, args.installers, args.verification, assets, args.components)
    if entry.stat().st_size >= 8 * 1024**2:
        raise ValueError("入口超过 8 MiB，请检查是否误带运行时")
    sums = "".join(f"{hash_file(path)}  {path.name}\n" for path in sorted(assets.iterdir()))
    (output / "SHA256SUMS.txt").write_text(sums, encoding="utf-8", newline="\n")
    print(f"{entry.name}  {entry.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
