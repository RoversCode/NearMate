"""Load the Core Audio bridge shipped beside this module, or build it once in development."""

from __future__ import annotations

import argparse
import ctypes as c
import functools
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile

_LIBRARY = "libnearmate_audio.dylib"
_SOURCE = Path(__file__).with_suffix(".m")
_BUILD_FLAGS = (
    "-dynamiclib", "-fobjc-arc", "-O3", "-Wall", "-Wextra",
    "-mmacosx-version-min=14.2", "-install_name", f"@rpath/{_LIBRARY}",
    "-framework", "Foundation", "-framework", "CoreAudio", "-framework", "AVFoundation",
)


def host_supports_taps() -> bool:
    """A stock development Electron build may lack the system-audio usage description."""
    host = os.environ.get("NEARMATE_AUDIO_HOST_PLIST")
    if not host or sys.flags.isolated:
        return True
    try:
        with Path(host).open("rb") as stream:
            description = plistlib.load(stream).get("NSAudioCaptureUsageDescription")
        return isinstance(description, str) and bool(description.strip())
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False


def build_library(directory: Path) -> Path:
    """Build atomically so simultaneous backend/sidecar starts never load a partial file."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / _LIBRARY
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        output = Path(tmp) / _LIBRARY
        subprocess.run(
            ["/usr/bin/xcrun", "clang", *_BUILD_FLAGS, str(_SOURCE), "-o", str(output)],
            check=True,
        )
        output.replace(target)
    return target


def _library_path() -> Path:
    bundled = _SOURCE.with_name(_LIBRARY)
    if bundled.is_file():
        return bundled
    # A packaged, isolated Python must never run a compiler or load a library from a user cache.
    if sys.flags.isolated or not _SOURCE.is_file():
        raise FileNotFoundError("Missing bundled Core Audio library.")
    digest = hashlib.sha256(_SOURCE.read_bytes() + repr(_BUILD_FLAGS).encode()).hexdigest()[:16]
    directory = Path.home() / "Library/Caches/NearMate/audio" / platform.machine() / digest
    target = directory / _LIBRARY
    return target if target.is_file() else build_library(directory)


@functools.lru_cache
def load_library(path: Path | None = None) -> c.CDLL:
    if sys.platform != "darwin":
        raise OSError("Core Audio requires macOS.")
    lib = c.CDLL(str(path or _library_path()))
    lib.nm_devices.argtypes = []
    lib.nm_devices.restype = c.c_void_p
    lib.nm_free.argtypes = [c.c_void_p]
    lib.nm_free.restype = None
    lib.nm_mic_permission.argtypes = []
    lib.nm_mic_permission.restype = c.c_int
    lib.nm_open.argtypes = [c.c_char_p, c.c_char_p, c.POINTER(c.c_double), c.POINTER(c.c_int)]
    lib.nm_open.restype = c.c_void_p
    lib.nm_read.argtypes = [c.c_void_p, c.c_void_p, c.c_uint32]
    lib.nm_read.restype = c.c_int
    lib.nm_route_changed.argtypes = [c.c_void_p, c.c_bool]
    lib.nm_route_changed.restype = c.c_bool
    lib.nm_close.argtypes = [c.c_void_p]
    lib.nm_close.restype = None
    return lib


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compile the NearMate Core Audio bridge.")
    parser.add_argument("--build", required=True, type=Path, metavar="PACKAGE_DIRECTORY")
    print(build_library(parser.parse_args().build))
