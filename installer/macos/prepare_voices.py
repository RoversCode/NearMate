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
)

ROOT = Path(__file__).resolve().parents[2]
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


def install(source: Path, destination: Path, model: dict) -> None:
    """APFS 优先克隆已核验的文件，更新时不覆盖用户目录内的任何内容。"""
    name = model["model_id"]
    target = destination / name
    if target.is_symlink():
        raise ValueError(f"请检查模型目录的符号链接 {target}")
    if target.exists():
        if not verified(destination, model):
            raise ValueError(f"保留现有目录 {target}，请先在控制台修复模型或更换目录")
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
        if args.verify_only:
            if not verified(SOURCE, model):
                raise RuntimeError(f"缺少文件或校验失败 {name}")
        else:
            SOURCE.mkdir(parents=True, exist_ok=True)
            download_pinned_model_files(
                {"model": model, "model_directory": str(SOURCE)}, Progress(), threading.Event()
            )
        if args.install:
            install(SOURCE, INSTALLED, model)


if __name__ == "__main__":
    main()
