"""按项目的发行清单下载可选音色模型，支持本机离线安装。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from companion.core.tts_setup_worker import download_pinned_model_files
from companion.core.voice_setup_assets import (
    published_model_matches,
    read_model_catalog,
    sha256_file,
)

ROOT = Path(__file__).resolve().parents[2]
OLD_MOSS_MANIFEST = "22047b7872604f1f781e32d5f7be6f2e72f712be53df8fc9c03a6cf475f254cf"
SOURCE = ROOT / "backend/data/streamvox/ckpts"
INSTALLED = Path.home() / "Library/Application Support/NearMate/streamvox/ckpts"


class Progress:
    def __init__(self) -> None:
        self.previous = None

    def send(self, message: dict) -> None:
        progress = message.get("progress", {})
        percent = int((progress.get("fraction") or 0) * 100)
        state = message["phase"], percent
        if state != self.previous:
            print(f"  {state[0]} {percent}%", flush=True)
            self.previous = state


def verified(root: Path, model: dict) -> bool:
    return published_model_matches(root, model, lambda: None, lambda _: None)


def upgrade_moss(source: Path, destination: Path, model: dict) -> None:
    """保留原有声码器与所有用户文件，以原子替换清单作为最后一步。"""
    name = model["model_id"]
    target = destination / name
    old = target / "manifest.json"
    backup = target / "manifest.v2.json"
    if (
        name != "moss-tts-nano-onnx"
        or old.is_symlink() or not old.is_file()
        or sha256_file(old) != OLD_MOSS_MANIFEST
        or backup.is_symlink() or (backup.exists() and sha256_file(backup) != OLD_MOSS_MANIFEST)
        or (target / "ckpt").is_symlink() or (target / "ckpt/gguf").is_symlink()
        or not verified(source, model)
    ):
        raise ValueError(f"保留现有目录 {target}，请先在控制台修复模型或更换目录")
    pending = []
    for item in model["files"]:
        relative = item["path"]
        current = target / relative
        if current.is_symlink() or not current.resolve().is_relative_to(target.resolve()):
            raise ValueError("MOSS 目录含不安全的路径")
        if current.exists():
            if not current.is_file() or sha256_file(current) != item["sha256"]:
                raise ValueError(f"保留已有文件，请先修复 {relative}")
        elif not relative.startswith("ckpt/gguf/"):
            raise ValueError(f"旧版模型不完整，缺少 {relative}")
        else:
            pending.append(item)

    with tempfile.TemporaryDirectory(dir=target, prefix=".upgrade-") as tmp:
        stage = Path(tmp)
        for item in pending:
            relative = item["path"]
            staged = stage / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name / relative, staged)
            if sha256_file(staged) != item["sha256"]:
                raise ValueError("MOSS 增量文件校验失败")
        new = stage / "manifest.json"
        shutil.copyfile(source / name / new.name, new)
        if sha256_file(new) != model["manifest_sha256"]:
            raise ValueError("MOSS 新版清单校验失败")
        if not backup.exists():
            with backup.open("xb") as handle:
                handle.write(old.read_bytes())
        if sha256_file(backup) != OLD_MOSS_MANIFEST:
            raise ValueError("MOSS 旧清单备份不完整")
        for item in pending:
            relative = item["path"]
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            # 同一文件系统内链接，遇到其他进程已写入的同名文件会失败，不会覆盖。
            (target / relative).hardlink_to(stage / relative)
        if sha256_file(old) != OLD_MOSS_MANIFEST:
            raise ValueError("MOSS 旧清单已被其他进程修改")
        new.replace(old)
        if not verified(destination, model):
            shutil.copyfile(backup, new)
            new.replace(old)
            raise RuntimeError("MOSS 更新后校验失败，已恢复旧清单")
    print("  已补齐 MOSS 的 GGUF 资产，原版清单保存在 manifest.v2.json", flush=True)


def install(source: Path, destination: Path, model: dict) -> None:
    """APFS 优先克隆已核验的文件，已知旧版 MOSS 仅补齐缺失的 GGUF 资产并备份清单。"""
    name = model["model_id"]
    target = destination / name
    if target.is_symlink():
        raise ValueError(f"请检查模型目录的符号链接 {target}")
    if model.get("format") == "streamvox.apple.1":
        # 只使用 SDK 内置的固定资产清单，包括各上游独立的许可和署名文件。
        from streamvox.assets.download import download_model

        download_model(
            model=name,
            target=destination,
            variant="apple",
            local_snapshot=source / name,
            revision=model["revision"],
            expected_manifest_sha256=model["manifest_sha256"],
        )
        print(f"  已安装并校验 {target}", flush=True)
        return
    if target.exists():
        if not verified(destination, model):
            upgrade_moss(source, destination, model)
            return
        print("  已安装且校验通过")
        return
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination, prefix=".install-") as temp:
        stage = Path(temp) / name
        # 不携带源目录的缓存、提示音、配置文件或其他用户数据。
        files = ["manifest.json", "LICENSE", "NOTICE", *(item["path"] for item in model["files"])]
        for relative in dict.fromkeys(files):
            origin = source / name / relative
            if not origin.resolve().is_relative_to((source / name).resolve()) or origin.is_symlink():
                raise ValueError(f"模型文件路径无效 {relative}")
            copy = stage / relative
            copy.parent.mkdir(parents=True, exist_ok=True)
            result = subprocess.run(["/bin/cp", "-c", origin, copy], stderr=subprocess.PIPE, check=False)
            if result.returncode:
                shutil.copy2(origin, copy)
        if not verified(Path(temp), model):
            raise RuntimeError(f"拷贝后校验失败 {name}")
        if target.is_symlink() or target.exists():
            raise FileExistsError(target)
        stage.rename(target)
        print(f"  已安装并校验 {target}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--install", action="store_true", help="把模型同步到当前用户的 NearMate 默认模型目录"
    )
    parser.add_argument("--verify-only", action="store_true", help="仅离线校验，绝不下载")
    args = parser.parse_args()
    if args.install and sys.platform != "darwin":
        parser.error("--install 只支持 macOS")
    models = read_model_catalog(ROOT / "installer/model-catalog.json")
    if not models:
        raise RuntimeError("缺少固定版本的模型清单")
    for name, model in models.items():
        print(f"{name}  {model['size_bytes'] / 2**30:.2f} GiB", flush=True)
        direct = args.install and model.get("format") == "streamvox.apple.1"
        if direct:
            if (INSTALLED / name).is_symlink():
                raise ValueError(f"请检查模型目录的符号链接 {INSTALLED / name}")
            if verified(INSTALLED, model):
                print("  已安装且校验通过")
                continue
            if verified(SOURCE, model):
                install(SOURCE, INSTALLED, model)
                continue
        if args.verify_only:
            if direct or not verified(SOURCE, model):
                raise RuntimeError(f"缺少文件或校验失败 {name}")
        else:
            # 没有本机快照时，安装版直接使用目标目录内的 SDK 增量缓存。
            root = INSTALLED if direct else SOURCE
            root.mkdir(parents=True, exist_ok=True)
            download_pinned_model_files(
                {"model": model, "model_directory": str(root)}, Progress(), threading.Event()
            )
        if args.install and not direct:
            install(SOURCE, INSTALLED, model)


if __name__ == "__main__":
    main()
