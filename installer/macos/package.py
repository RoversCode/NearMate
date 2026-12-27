"""Assemble the relocatable macOS runtime inside the freshly built Electron shell."""

from __future__ import annotations

import ast
import hashlib
import importlib.metadata
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCH = {"arm64": "arm64", "x86_64": "x64"}[platform.machine()]
SHELL = ROOT / "installer/staging/macos-shell" / ("mac-arm64" if ARCH == "arm64" else "mac")
APP = SHELL / "NearMate.app"
RUNTIME = APP / "Contents/Resources/runtime"
SITE = "python/lib/python3.12/site-packages"
PATHS = {
    "python": "python/bin/python3.12",
    "backend": "backend",
    "native": f"{SITE}/streamvox/bin",
    "shared": "shared",
    "console": "console/dist",
    "aec_package": f"{SITE}/audio_aec_sidecar",
    "model_catalog": "model-catalog.json",
    "seed_character_cards": "backend/seed-character-cards",
    "assets": "assets",
    "livekit_server": "tools/livekit/livekit-server",
}
IGNORE = shutil.ignore_patterns(
    "__pycache__", "*.pyc", "*.pyo", ".DS_Store", "direct_url.json", "*.egg-info"
)


def command(*args: str | Path) -> str:
    return subprocess.check_output([str(arg) for arg in args], text=True).strip()


def copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, ignore=IGNORE, dirs_exist_ok=True)
    else:
        shutil.copy2(source, target)


def sign(path: Path, *, audio: bool = False, deep: bool = False) -> None:
    flags = ["--force", "--sign", "-", "--timestamp=none"]
    if audio:
        flags += ["--entitlements", str(HERE / "entitlements.plist")]
    if deep:
        flags.append("--deep")
    subprocess.run(["/usr/bin/codesign", *flags, str(path)], check=True)


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def copy_dependencies(target: Path) -> None:
    """Ship only runtime distributions selected by the lock, never an entire dev venv."""
    packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    versions = {}
    for package in packages:
        versions.setdefault(package["name"], set()).add(package["version"])
    requirements = command(
        "uv",
        "export",
        "--frozen",
        "--no-dev",
        "--no-emit-project",
        "--no-hashes",
        "--no-annotate",
    )
    names = {"streamvox"}
    if platform.machine() == "arm64":
        names.add("nearmate-turn")
    for line in requirements.splitlines():
        if not line or line.startswith(("#", ".", "-")):
            continue
        req = Requirement(line)
        if not req.marker or req.marker.evaluate():
            names.add(canonicalize_name(req.name))
    source = Path(sysconfig.get_path("purelib"))
    for name in sorted(names):
        dist = importlib.metadata.distribution(name)
        if dist.version not in versions[name]:
            raise RuntimeError(f"{name} {dist.version} does not match uv.lock")
        for file in dist.files or ():
            if ".." in file.parts or file.is_absolute() or "__pycache__" in file.parts:
                continue
            if file.suffix in {".pyc", ".pyo"} or file.name in {
                "direct_url.json",
                "INSTALLER",
                "REQUESTED",
            }:
                continue
            src = Path(dist.locate_file(file))
            if not src.is_file():
                continue
            if not src.resolve().is_relative_to(source.resolve()):
                raise RuntimeError(f"Dependency outside the project environment: {file}")
            copy(src, target / file)


def prepare_audio_libraries(modules: Path) -> None:
    """Keep one slice per Mach-O file in this architecture-specific bundle."""
    sherpa = modules / "sherpa_onnx/lib"
    alias = sherpa / "libonnxruntime.dylib"
    for versioned in sherpa.glob("libonnxruntime.*.dylib"):
        if alias.is_file() and sha256(alias) == sha256(versioned):
            alias.unlink()
            alias.symlink_to(versioned.name)
            break
    arch = platform.machine()
    for directory in (modules / "onnxruntime/capi", sherpa):
        for lib in directory.iterdir():
            if lib.suffix not in {".so", ".dylib"} or lib.is_symlink():
                continue
            slices = command("/usr/bin/lipo", "-archs", lib).split()
            if arch not in slices:
                raise RuntimeError(f"Missing {arch} slice for {lib.name}")
            if len(slices) > 1:
                native = lib.with_suffix(".thin")
                command("/usr/bin/lipo", lib, "-thin", arch, "-output", native)
                shutil.copymode(lib, native)
                native.replace(lib)
                sign(lib)


def relocate_python(lib: Path) -> None:
    """Make the copied interpreter and its sysconfig data follow the installed app."""
    library = lib / "libpython3.12.dylib"
    subprocess.run(
        ["/usr/bin/install_name_tool", "-id", f"@rpath/{library.name}", library],
        check=True,
    )
    sign(library)

    # uv 写入的 prefix 是构建机上的解释器目录。安装位置由用户决定，
    # 只替换配置值中的这个前缀，保留编译选项、数字和相对路径。
    (config,) = (lib / "python3.12").glob("_sysconfigdata_*.py")
    assignment = config.read_text(encoding="utf-8").partition("build_time_vars =")[2]
    values = ast.literal_eval(assignment.strip())
    prefix = values["prefix"]
    if not Path(prefix).is_absolute() or prefix == "/":
        raise ValueError("Expected an absolute standalone Python prefix")
    with config.open("w", encoding="utf-8") as out:
        out.write("import sys\n\nbuild_time_vars = {\n")
        for name, value in values.items():
            expression = repr(value)
            if isinstance(value, str) and prefix in value:
                expression = " + sys.base_prefix + ".join(map(repr, value.split(prefix)))
            out.write(f"    {name!r}: {expression},\n")
        out.write("}\n")


def install_python() -> None:
    if platform.python_version() != "3.12.13" or sys.prefix == sys.base_prefix:
        raise RuntimeError("Build with the project's uv-managed CPython 3.12.13 environment")
    base = Path(sys.base_prefix)
    if not (base / "lib/libpython3.12.dylib").is_file():
        raise RuntimeError("The macOS package requires a relocatable standalone Python distribution")
    python = RUNTIME / PATHS["python"]
    copy(base / "bin/python3.12", python)
    sign(python, audio=True)
    for alias in ("python", "python3"):
        (python.parent / alias).symlink_to(python.name)
    lib = RUNTIME / "python/lib"
    for source in (base / "lib").glob("*.dylib"):
        copy(source, lib / source.name)
    shutil.copytree(
        base / "lib/python3.12",
        lib / "python3.12",
        ignore=shutil.ignore_patterns(
            "site-packages", "__pycache__", "*.pyc", "test", "tests", "idlelib", "ensurepip"
        ),
    )
    relocate_python(lib)
    modules = RUNTIME / SITE
    copy_dependencies(modules)
    prepare_audio_libraries(modules)
    copy(ROOT / "backend/src/companion", modules / "companion")
    for name in ("audio_aec_poc", "audio_aec_sidecar"):
        copy(ROOT / "tools/audio-aec-poc/src" / name, modules / name)
    subprocess.run(
        [
            sys.executable,
            str(modules / "audio_aec_poc/macos_audio.py"),
            "--build",
            str(modules / "audio_aec_poc"),
        ],
        check=True,
    )
    sign(modules / "audio_aec_poc/libnearmate_audio.dylib", audio=True)
    for alias, source in {
        "cua-driver": "cua_driver/bin/cua-driver",
        "claude": "claude_agent_sdk/_bundled/claude",
    }.items():
        executable = modules / source
        if not os.access(executable, os.X_OK):
            raise RuntimeError(f"Missing SDK executable: {source}")
        (python.parent / alias).symlink_to(os.path.relpath(executable, python.parent))


def install_tools() -> None:
    """Relocate FFmpeg and all non-system libraries to the app; keep their notices."""
    seen = {}
    media = RUNTIME / "tools/ffmpeg/bin"

    def notices(src: Path) -> None:
        for directory in src.parents:
            if (directory / "INSTALL_RECEIPT.json").is_file():
                for item in directory.iterdir():
                    if item.is_file() and item.name.upper().startswith(
                        ("LICENSE", "NOTICE", "COPYING", "COPYRIGHT")
                    ):
                        copy(item, RUNTIME / "licenses/tools" / directory.parent.name / item.name)
                break

    def relocate(source: Path, name: str) -> None:
        resolved = source.resolve(strict=True)
        if name in seen:
            if seen[name] != resolved:
                raise RuntimeError(f"Conflicting FFmpeg library: {name}")
            return
        seen[name] = resolved
        dest = media / name
        copy(resolved, dest)
        notices(resolved)
        dest.chmod(0o755)
        changes = []
        if name.endswith(".dylib"):
            changes += ["-id", f"@loader_path/{name}"]
        for row in command("/usr/bin/otool", "-L", resolved).splitlines()[1:]:
            lib = row.strip().partition(" (")[0]
            if lib.startswith(("/System/", "/usr/lib/")):
                continue
            if not lib.startswith("/"):
                raise RuntimeError(
                    f"Expected a Homebrew FFmpeg installation, found {lib} in {resolved.name}"
                )
            dependency = Path(lib)
            if dependency.resolve() == resolved:
                continue
            relocate(dependency, dependency.name)
            changes += ["-change", lib, f"@loader_path/{dependency.name}"]
        if changes:
            command("/usr/bin/install_name_tool", *changes, dest)
            sign(dest)

    for tool in ("ffmpeg", "ffprobe", "livekit-server"):
        location = shutil.which(tool)
        if not location:
            raise RuntimeError(f"Install {tool} with Homebrew before building")
        if tool == "livekit-server":
            source = Path(location).resolve()
            copy(source, RUNTIME / PATHS["livekit_server"])
            notices(source)
            print(command(source, "-v"))
        else:
            relocate(Path(location), tool)
            command(media / tool, "-version")


def install_assets() -> None:
    from companion.runtime_assets.apple import realtime_manifest

    backend = RUNTIME / "backend"
    for name in ("assets", "shared", "console/dist", "backend/assets"):
        copy(ROOT / name, RUNTIME / name)
    copy(ROOT / "installer/release-env.yaml", backend / "config/env.yaml")
    copy(ROOT / "backend/config/realtime_audio.yaml", backend / "config/realtime_audio.yaml")
    copy(ROOT / "installer/model-catalog.json", RUNTIME / PATHS["model_catalog"])
    for name in ("s2-pro-4b-gguf.md", "voxcpm2-gguf.md", "breeze-tts-2-gguf.md"):
        copy(ROOT / "backend/data/streamvox_model" / name, backend / "data/streamvox_model" / name)
    for name in (
        "LICENSE",
        "NOTICE",
        "THIRD_PARTY_NOTICES.md",
        "installer/licenses",
    ):
        copy(ROOT / name, RUNTIME / "licenses" / Path(name).name)
    manifest = realtime_manifest(json.loads((ROOT / "installer/realtime-assets.json").read_text()))
    if ARCH == "arm64" and not any(item.get("apple_native") for item in manifest["assets"]):
        raise RuntimeError("Missing native Qwen3-ASR SDK pin")
    (RUNTIME / "licenses/realtime-assets.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for item in manifest["assets"]:
        src = ROOT / "backend/ckpt" / item["path"]
        if src.stat().st_size != item["size_bytes"] or sha256(src) != item["sha256"]:
            raise RuntimeError(f"Unverified checkpoint: {item['path']}")
        copy(src, backend / "ckpt" / item["path"])
    if ARCH == "arm64":
        from companion.audio.apple.text_eou import prepare_sme_graphs

        prepare_sme_graphs(backend / "ckpt/turn_detector")
    for name in ("LocationList/China-City-List-latest.csv", "tokenizer.json"):
        copy(ROOT / "backend/ckpt" / name, backend / "ckpt" / name)
    # Ship only the original tracked seed files. Never copy the user's settings or prompt cache.
    seeds = RUNTIME / PATHS["seed_character_cards"]
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "seeds.tar"
        # These paths are writable during development. Use committed seeds, not local overrides.
        command(
            "git",
            "archive",
            "--format=tar",
            "-o",
            archive,
            "HEAD:backend/data/character-cards",
            "active.json",
            "huohua",
            "yae-miko",
        )
        with tarfile.open(archive) as bundle:
            bundle.extractall(tmp, filter="data")
        for card in ("huohua", "yae-miko"):
            copy(Path(tmp) / card, seeds / card)
            command(
                sys.executable, ROOT / "installer/prepare_character_seed.py", Path(tmp) / card, seeds / card
            )
        copy(Path(tmp) / "active.json", seeds / "active.json")


def set_minimum_system_version() -> None:
    """Homebrew and MLX select native builds based on the build host."""
    plist = APP / "Contents/Info.plist"
    info = plistlib.loads(plist.read_bytes())
    minimum = tuple(map(int, info["LSMinimumSystemVersion"].split(".")))
    libraries = [
        RUNTIME / PATHS["python"],
        RUNTIME / PATHS["livekit_server"],
        RUNTIME / "tools/ffmpeg/bin/ffmpeg",
        RUNTIME / "tools/ffmpeg/bin/ffprobe",
        *(p for p in RUNTIME.rglob("*") if p.suffix in {".so", ".dylib"} and not p.is_symlink()),
    ]
    for offset in range(0, len(libraries), 64):
        headers = command(
            "/usr/bin/otool", "-arch", platform.machine(), "-l", *libraries[offset : offset + 64]
        )
        for row in headers.splitlines():
            if row.strip().startswith("minos "):
                minimum = max(minimum, tuple(map(int, row.split()[-1].split("."))))
    info["LSMinimumSystemVersion"] = ".".join(map(str, minimum))
    plist.write_bytes(plistlib.dumps(info, sort_keys=False))
    print(f"Minimum macOS version for this build: {info['LSMinimumSystemVersion']}", flush=True)


def write_manifest() -> None:
    required = [
        PATHS["python"],
        PATHS["livekit_server"],
        PATHS["model_catalog"],
        f"{SITE}/companion/core/main.py",
        f"{SITE}/audio_aec_sidecar/main.py",
        f"{SITE}/audio_aec_poc/libnearmate_audio.dylib",
        "assets/icon.png",
        "shared/default-settings.json",
        "shared/macos-settings.json",
        "shared/dev-ports.json",
        "console/dist/index.html",
        "backend/config/env.yaml",
        "backend/config/realtime_audio.yaml",
        "backend/seed-character-cards/huohua/card.yaml",
        "tools/ffmpeg/bin/ffmpeg",
        "tools/ffmpeg/bin/ffprobe",
    ]
    required.extend(
        f"{PATHS['native']}/{p.name}" for p in sorted((RUNTIME / PATHS["native"]).glob("*.dylib"))
    )
    records = []
    for path in sorted(RUNTIME.rglob("*")):
        if path.is_symlink():
            if not path.resolve(strict=True).is_relative_to(RUNTIME):
                raise RuntimeError(f"Link points outside runtime: {path}")
            continue
        if path.is_file():
            records.append(
                {
                    "path": path.relative_to(RUNTIME).as_posix(),
                    "size": path.stat().st_size,
                    "sha256": sha256(path),
                }
            )
    if missing := set(required).difference(r["path"] for r in records):
        raise RuntimeError(f"Missing required runtime files: {sorted(missing)}")
    payload = {
        "schema_version": 3,
        "product": "NearMate",
        "platform": "macos-" + ARCH,
        "python_version": platform.python_version(),
        "profile": "macos",
        "paths": PATHS,
        "required_files": required,
        "files": records,
    }
    (RUNTIME / "runtime-manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def main() -> None:
    os.chdir(ROOT)
    if not (APP / "Contents/MacOS/NearMate").is_file() or RUNTIME.exists():
        raise RuntimeError("Build a fresh macOS Electron shell before assembling the runtime")
    print("Installing private Python and audio runtime", flush=True)
    install_python()
    print("Installing media tools", flush=True)
    install_tools()
    print("Verifying model assets and installing seeds", flush=True)
    install_assets()
    set_minimum_system_version()
    write_manifest()
    sign(APP, deep=True, audio=True)
    subprocess.run([sys.executable, HERE / "verify.py", APP], check=True)
    destination = ROOT / "dist" / f"macos-{ARCH}" / APP.name
    destination.parent.mkdir(exist_ok=True, parents=True)
    if destination.is_symlink():
        raise ValueError(f"Refusing to replace linked destination {destination}")
    if destination.exists():
        manifest = destination / "Contents/Resources/runtime/runtime-manifest.json"
        if not manifest.is_file() or json.loads(manifest.read_text()).get("product") != "NearMate":
            raise ValueError(f"Unrecognized app at {destination}")
        # A failed build must leave the last working application intact.
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            previous = destination.rename(Path(tmp) / APP.name)
            try:
                APP.rename(destination)
            except BaseException:
                previous.rename(destination)
                raise
    else:
        APP.rename(destination)
    print(destination, flush=True)


if __name__ == "__main__":
    main()
