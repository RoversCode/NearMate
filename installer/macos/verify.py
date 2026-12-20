"""Verify the signed bundle, its pinned files, private runtime and native audio stack."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path


def bundle_environment(root: Path, python: Path, temp: str) -> dict[str, str]:
    """Run the packaged interpreter with isolated fixtures and without a developer PATH."""
    manifest = root / "runtime-manifest.json"
    env = {k: os.environ[k] for k in ("HOME", "LOGNAME", "TMPDIR", "LANG", "USER") if k in os.environ}
    env.update(
        NEARMATE_PACKAGED="1",
        NEARMATE_RUNTIME_PROFILE="macos",
        NEARMATE_RUNTIME_MANIFEST=str(manifest),
        NEARMATE_RESOURCE_ROOT=str(root.parent),
        NEARMATE_RUNTIME_ROOT=str(root),
        NEARMATE_DATA_ROOT=temp,
        NUMBA_CACHE_DIR=f"{temp}/cache/numba",
        STREAMVOX_HOME=f"{temp}/streamvox",
        PATH=f"{python.parent}:{root}/tools/ffmpeg/bin:{root}/tools/livekit:/usr/bin:/bin:/usr/sbin:/sbin",
    )
    return env


def verify(app: Path) -> None:
    app = app.resolve(strict=True)
    root = app / "Contents/Resources/runtime"
    manifest = root / "runtime-manifest.json"
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
    layout = json.loads(manifest.read_text(encoding="utf-8"))
    for entry in layout["files"]:
        path = root / entry["path"]
        if not path.resolve(strict=True).is_relative_to(root):
            raise ValueError(f"Path outside runtime: {path}")
        with path.open("rb") as file:
            if (
                path.stat().st_size != entry["size"]
                or hashlib.file_digest(file, "sha256").hexdigest() != entry["sha256"]
            ):
                raise RuntimeError(f"Invalid runtime file: {path}")
    print(f"Verified {len(layout['files'])} runtime files", flush=True)
    python = root / layout["paths"]["python"]
    with tempfile.TemporaryDirectory(prefix="NearMate smoke ") as temp:
        env = bundle_environment(root, python, temp)
        for tool, option in (("livekit-server", "-v"), ("ffmpeg", "-version"), ("ffprobe", "-version")):
            subprocess.run([tool, option], env=env, check=True, timeout=15, stdout=subprocess.DEVNULL)
        probe = Path(__file__).resolve().parents[1] / "verify_native_audio_runtime.py"
        subprocess.run(
            [python, "-I", "-B", "-X", "utf8", probe, root / layout["paths"]["model_catalog"]],
            cwd=root / "backend",
            env=env,
            check=True,
            timeout=180,
        )
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application", type=Path)
    verify(parser.parse_args().application)
