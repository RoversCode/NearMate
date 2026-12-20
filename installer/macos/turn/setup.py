"""Build the optional NearMate turn detection operator on Apple Silicon."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

from setuptools import setup
from setuptools.command.bdist_wheel import bdist_wheel
from setuptools.command.build_py import build_py

HERE = Path(__file__).resolve().parent


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def archive(url: str, name: str, expected: str) -> Path:
    cache = Path(os.environ.get("NEARMATE_BUILD_CACHE", Path.home() / "Library/Caches/NearMate/build"))
    cache.mkdir(exist_ok=True, parents=True)
    target = cache / name
    if target.is_file() and digest(target) == expected:
        return target
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as handle:
        partial = Path(handle.name)
    try:
        subprocess.run(
            [
                "/usr/bin/curl",
                "--disable",
                "--fail",
                "--location",
                "--proto",
                "=https",
                "--retry",
                "4",
                "--connect-timeout",
                "20",
                "--output",
                str(partial),
                url,
            ],
            check=True,
        )
        if digest(partial) != expected:
            raise ValueError(f"SHA256 mismatch: {name}")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def build_turn_operator(binaries: Path) -> None:
    """Build a local ORT custom op where the toolchain supports Arm SME."""
    output = binaries / "libnearmate_turn.dylib"
    output.unlink(missing_ok=True)
    if platform.machine() != "arm64":
        return
    try:
        header = archive(
            "https://raw.githubusercontent.com/microsoft/onnxruntime/v1.21.1/"
            "include/onnxruntime/core/session/onnxruntime_c_api.h",
            "onnxruntime_c_api-1.21.1.h",
            "7783e9664bdb0b1b36145b5c8587dd1bc9a399aa000edf2e3dd03003cafc6882",
        )
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copyfile(header, Path(tmp) / "onnxruntime_c_api.h")
            # Apple supports streaming SVE instructions inside SME functions. A generic
            # armv9 target could also emit non-streaming SVE outside those functions.
            subprocess.run(
                [
                    "/usr/bin/xcrun",
                    "clang++",
                    "-O3",
                    "-std=c++17",
                    "-dynamiclib",
                    "-fvisibility=hidden",
                    "-march=armv8.5-a+sme",
                    "-mmacosx-version-min=15.0",
                    "-I",
                    tmp,
                    "-install_name",
                    f"@loader_path/{output.name}",
                    HERE / "turn_sme.cpp",
                    "-o",
                    output,
                ],
                check=True,
            )
    except (OSError, subprocess.CalledProcessError) as error:
        output.unlink(missing_ok=True)
        print(
            f"Building without optional SME acceleration. ONNX Runtime remains enabled. {error}", flush=True
        )
        return
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", output], check=True)


class BuildOperator(build_py):
    def run(self):
        super().run()
        build_turn_operator(Path(self.build_lib) / "nearmate_turn")


class MacWheel(bdist_wheel):
    def finalize_options(self):
        super().finalize_options()
        self.root_is_pure = False

    def get_tag(self):
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise RuntimeError("The optional turn operator requires Apple Silicon")
        return "cp312", "none", "macosx_15_0_arm64"


setup(cmdclass={"build_py": BuildOperator, "bdist_wheel": MacWheel})
