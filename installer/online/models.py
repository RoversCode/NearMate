"""将已验收运行时中的模型与公开固定版本逐项核对，生成安装器所需的清单。"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import subprocess
import tempfile

from installer.package_download_archives import hash_file


CATALOG = Path(__file__).resolve().parents[1] / "realtime-assets.json"
REMOTE = re.compile(
    r"https://www\.modelscope\.cn/api/v1/models/ChengHee/(?:NearMate|StreamVox-Qwen3-ASR-0\.6B-Apple)"
    r"/repo\?Revision=[0-9a-f]{40}&FilePath=[a-zA-Z0-9._%-]+"
)


def manifest_models(rows: list[dict]) -> list[dict]:
    result = []
    seen = set()
    if not rows:
        raise ValueError("运行时模型清单为空")
    for row in rows:
        relative = row["path"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", relative) or any(
            part in {".", ".."} for part in relative.split("/")
        ):
            raise ValueError(f"模型相对路径无效：{relative}")
        name = f"model-{row['sha256']}.bin"
        if not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) or not 0 < row["size_bytes"] < 2**31:
            raise ValueError("模型大小或摘要无效")
        if name in seen or relative.casefold() in seen:
            raise ValueError("重复的模型摘要或目标路径")
        seen.update((name, relative.casefold()))
        url = row["urls"][0]
        if not REMOTE.fullmatch(url):
            raise ValueError(f"模型未固定到已知魔搭仓库的提交：{relative}")
        result.append(dict(name=name, bytes=row["size_bytes"], sha256=row["sha256"],
                           url=url, target=relative))
    return result


def checked_models(runtime: Path, rows: list[dict]) -> list[dict]:
    result = manifest_models(rows)
    prefix = runtime.resolve(strict=True) / "backend/ckpt"
    for row in result:
        source = prefix / PurePosixPath(row["target"])
        if (source.resolve(strict=True) != source or not source.is_file()
                or source.stat().st_size != row["bytes"] or hash_file(source) != row["sha256"]):
            raise ValueError(f"来源与已安装的模型不一致：{row['target']}")
    return result


def inno_layout(files: list[dict]) -> str:
    prefix = PureWindowsPath(r"resources\runtime\backend\ckpt")
    excluded = ",".join("\\" + str(prefix / file["target"]) for file in files)
    lines = [
        'Source: "{#PackageRoot}\\*"; DestDir: "{app}"; '
        f'Excludes: "{excluded}"; Flags: recursesubdirs createallsubdirs ignoreversion'
    ]
    checks = []
    for file in files:
        path = prefix / file["target"]
        lines.append(
            f'Source: "{{src}}\\{file["name"]}"; DestDir: "{{app}}\\{path.parent}"; DestName: "{path.name}"; '
            f'ExternalSize: {file["bytes"]}; Hash: "{file["sha256"]}"; Flags: external ignoreversion'
        )
        checks.append(f"  if not ModelValid('{file['name']}', '{file['sha256']}') then Exit;")
    # 在线组件被单独运行时也必须在清理旧程序前拦住损坏的分卷。Inno 复制时再核对一次。
    lines += [
        "[Code]",
        "function ModelValid(Name, Digest: String): Boolean;",
        "var Path: String;",
        "begin",
        "  Path := ExpandConstant('{src}\\') + Name;",
        "  Result := FileExists(Path) and (CompareText(GetSHA256OfFile(Path), Digest) = 0);",
        "end;",
        "function PrepareToInstall(var NeedsRestart: Boolean): String;",
        "begin",
        "  Result := '语音模型不完整。请使用 NearMate 在线安装器补齐文件后重试。';",
        *checks,
        "  Result := '';",
        "end;",
    ]
    return "\n".join(lines) + "\n"


def windows_layout(runtime: Path, output: Path, profile: str):
    manifest = runtime / "runtime-manifest.json"
    layout = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if layout["profile"] != profile or layout["platform"] != "windows-x64":
        raise ValueError("运行时平台与安装包配置不匹配")
    files = checked_models(runtime, json.loads(CATALOG.read_bytes())["assets"])
    definition = inno_layout(files)
    (output / "online.iss").write_text(definition, encoding="utf-8-sig")
    metadata = dict(models=files, runtime_sha256=hash_file(manifest),
                    layout_sha256=hashlib.sha256(definition.encode("utf-8")).hexdigest())
    (output / "online.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")


def asset_record(file: Path) -> dict:
    if not file.is_file() or file.is_symlink() or not 0 < file.stat().st_size < 2**31:
        raise ValueError(f"无效的组件文件：{file}")
    return dict(name=file.name, bytes=file.stat().st_size, sha256=hash_file(file))


def windows_components(root: Path, assets: Path) -> dict:
    models = manifest_models(json.loads(CATALOG.read_bytes())["assets"])
    expected = hashlib.sha256(inno_layout(models).encode("utf-8")).hexdigest()
    components = {}
    for profile in ("cuda", "universal"):
        folder = root / profile
        metadata = json.loads((folder / "online.json").read_bytes())
        if metadata["models"] != models or metadata["layout_sha256"] != expected:
            raise ValueError(f"{profile} 模型清单与编译时不一致")
        source = folder / f"NearMate-{profile}-runtime.exe"
        record = asset_record(source)
        if record["sha256"] != (folder / "runtime.sha256").read_text().strip().lower():
            raise ValueError(f"{profile} 组件大小或摘要已改变")
        target = assets / source.name
        with source.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst, 4 * 1024**2)
        if record != asset_record(target):
            raise ValueError(f"{profile} 组件复制不完整")
        components[profile] = record
    return dict(components=components, models=models)


def mac_components(app: Path, assets: Path, version: str) -> dict:
    from backend.src.companion.runtime_assets.apple import realtime_manifest

    pins = realtime_manifest(json.loads(CATALOG.read_bytes()))["assets"]
    if not any(row.get("apple_native") for row in pins):
        raise ValueError("缺少 Apple Silicon 对应的固定模型清单")
    files = checked_models(app / "Contents/Resources/runtime", pins)
    archive = assets / f"NearMate-v{version}-macos-runtime.zip"
    # 原件始终来自只读镜像。只打包 Contents，缺模型的中间产物不会被 Finder 当作完整应用。
    with tempfile.TemporaryDirectory() as temp:
        core = Path(temp) / "core"
        subprocess.run(["/usr/bin/ditto", app, core], check=True)
        for item in files:
            (core / "Contents/Resources/runtime/backend/ckpt" / item["target"]).unlink()
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", core, archive], check=True)
    return dict(core=asset_record(archive), models=files, executable=asset_record(app / "Contents/MacOS/NearMate"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["universal", "cuda"])
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    windows_layout(args.runtime, args.output, args.profile)
