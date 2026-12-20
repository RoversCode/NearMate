"""Build the macOS wheel from the same upstream Python sources and llama.cpp ABI as Windows."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from setuptools import setup
from setuptools.command.bdist_wheel import bdist_wheel
from setuptools.command.build_py import build_py

HERE = Path(__file__).resolve().parent
SOURCE = "7b8080ced6411af61384293156c4a3a274fbe0f0"
SDK_DIGEST = "0b9751fa26971b4261da94f0c0d459a62f8f4feb062a50770b61f9ff10ad1708"
ARCHIVES = {
    "arm64": ("arm64", "c00f88a97d289338e98d4ccf16ffeccd9aeb95afd7da84d1f79c96a7ccdfbbcb"),
    "x86_64": ("x64", "95dc05176274b87ffb94b7214b8cd9b1326295a34bbc96e5e9d37dcfedb11f46"),
}
LIBRARIES = (
    "libllama",
    "libggml",
    "libggml-base",
    "libggml-blas",
    "libggml-cpu",
    "libggml-metal",
    "libggml-rpc",
)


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


def build_turn_operator(binaries: Path, checksums: dict[str, str]) -> None:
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
    checksums[output.name] = digest(output)


def install_native(destination: Path) -> None:
    arch, sha256 = ARCHIVES[platform.machine()]
    name = f"llama-b8683-bin-macos-{arch}.tar.gz"
    package = archive(f"https://github.com/ggml-org/llama.cpp/releases/download/b8683/{name}", name, sha256)
    binaries = destination / "bin"
    binaries.mkdir(exist_ok=True)
    # b8683 only ships the Metal plugin in its Apple Silicon archive.
    libraries = [lib for lib in LIBRARIES if arch == "arm64" or lib != "libggml-metal"]
    if arch == "x64":
        (binaries / "libggml-metal.dylib").unlink(missing_ok=True)
    checksums = {}
    with tarfile.open(package) as bundle:
        # Only copy regular dylibs. Wheels cannot represent upstream's chain of symlinks.
        for lib in libraries:
            candidates = [
                item
                for item in bundle.getmembers()
                if item.isfile()
                and Path(item.name).name.partition(".")[0] == lib
                and item.name.endswith(".dylib")
            ]
            if len(candidates) != 1:
                raise RuntimeError(f"Missing or ambiguous {lib} in {name}")
            target = binaries / f"{lib}.dylib"
            with bundle.extractfile(candidates[0]) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            target.chmod(0o755)
            command = ["/usr/bin/install_name_tool", "-id", f"@loader_path/{target.name}"]
            for dependency in libraries:
                if dependency != lib:
                    command.extend(
                        ["-change", f"@rpath/{dependency}.0.dylib", f"@loader_path/{dependency}.dylib"]
                    )
            subprocess.run([*command, str(target)], check=True)
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(target)], check=True)
            checksums[target.name] = digest(target)
    build_turn_operator(binaries, checksums)
    manifest = {
        "llama": "b8683",
        "llama_tag": "b8683",
        "llama_commit": "d0a6dfeb28a09831d904fc4d910ddb740da82834",
        "arch": arch,
        "archive_sha256": sha256,
        "files": checksums,
    }
    (binaries / "native-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (destination / "macos_native.py").write_text(
        f"NATIVE_DLL_SHA256 = {checksums!r}\n\ndef native_manifest():\n    return {manifest!r}\n",
        encoding="utf-8",
    )


class BuildRuntime(build_py):
    def run(self):
        if platform.system() != "Darwin" or platform.machine() not in ARCHIVES:
            raise RuntimeError("This wheel requires a native macOS build host")
        sdk = archive(
            f"https://codeload.github.com/RoversCode/StreamVox/tar.gz/{SOURCE}",
            f"StreamVox-{SOURCE}.tar.gz",
            SDK_DIGEST,
        )
        output = Path(self.build_lib)
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(sdk) as archive_file:
                archive_file.extractall(tmp, filter="data")
            root = Path(tmp) / f"StreamVox-{SOURCE}"
            subprocess.run(["/usr/bin/git", "apply", str(HERE / "macos.patch")], check=True, cwd=root)
            for module in ("streamvox", "streamvox_runtime"):
                shutil.copytree(root / module, output / module, dirs_exist_ok=True)
            package = output / "streamvox"
            for helper in ("audio_io.py", "streaming_context.py"):
                shutil.copyfile(HERE / helper, package / helper)
            for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
                shutil.copyfile(root / name, package / name)
            shutil.copytree(root / "third_party/licenses", package / "licenses", dirs_exist_ok=True)
            install_native(package)


class MacWheel(bdist_wheel):
    def finalize_options(self):
        super().finalize_options()
        self.root_is_pure = False

    def get_tag(self):
        return ("cp312", "none", f"macosx_14_0_{platform.machine()}")


setup(cmdclass={"build_py": BuildRuntime, "bdist_wheel": MacWheel})
