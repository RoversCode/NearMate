"""Build and exercise the HAL bridge without starting a tap or microphone."""

import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "darwin", "Core Audio is a macOS framework")
class TestCoreAudioNative(unittest.TestCase):
    def test_bundle_build_and_read_only_device_snapshot(self):
        source = Path(__file__).resolve().parents[1] / "src/audio_aec_poc/macos_audio.py"
        self.assertTrue(source.is_file(), "macOS bundle needs a build entry point")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "NearMate runtime" / "audio_aec_poc"
            subprocess.run([sys.executable, str(source), "--build", str(output)], check=True)
            library = output / "libnearmate_audio.dylib"
            self.assertIn(platform.machine(), subprocess.check_output(["file", library], text=True))

            from audio_aec_poc.macos_audio import load_library

            api = load_library(library)
            raw = api.nm_devices()
            self.assertTrue(raw)
            try:
                import ctypes

                devices = json.loads(ctypes.string_at(raw))
            finally:
                api.nm_free(raw)
            self.assertIsInstance(devices, list)
            for device in devices:
                self.assertTrue(device["id"] and device["name"])
                self.assertTrue(device["inputs"] + device["outputs"] > 0)
            self.assertEqual(len({d["id"] for d in devices}), len(devices))
            for kind in ("input", "output"):
                self.assertLessEqual(sum(d[f"default_{kind}"] for d in devices), 1)

    def test_synthetic_hal_streams_and_backpressure(self):
        source = Path(__file__).resolve().parents[1] / "src/audio_aec_poc/macos_audio.m"
        self.assertTrue(source.is_file(), "macOS needs a native nonblocking audio callback")
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(__file__).with_name("macos_audio_harness.m")
            test_program = Path(tmp) / "test-audio"
            subprocess.run([
                "xcrun", "clang", "-fobjc-arc", "-Wall", "-Wextra", "-Werror",
                "-mmacosx-version-min=14.2", "-framework", "Foundation", "-framework", "CoreAudio",
                "-framework", "AVFoundation", str(harness), "-o", str(test_program),
            ], check=True)
            subprocess.run([str(test_program)], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
