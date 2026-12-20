"""Exercise macOS routing with synthetic HAL data; no permission requests."""

import sys

import numpy as np
import pytest

from audio_aec_poc.session_transport import detect_capture_profile


def test_darwin_never_requests_wasapi_loopbacks(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert detect_capture_profile().value == "macos_core_audio"


@pytest.fixture
def audio():
    from audio_aec_poc import macos_capture

    return macos_capture


class Stream:
    def __init__(self, rate=48000, *, failed=False):
        self.sample_rate = rate
        self.offset = 0
        self.closed = False
        self.failed = failed
        self.changed = False

    def read_into(self, pair):
        if self.failed:
            raise OSError("Device unavailable")
        assert not self.closed
        t = np.arange(self.offset, self.offset + len(pair)) / self.sample_rate
        pair[:, 0] = 0.1 * np.sin(2 * np.pi * 600 * t)
        pair[:, 1] = -2 * pair[:, 0]
        self.offset += len(pair)

    def route_changed(self, *, follow_default):
        return follow_default and self.changed

    def close(self):
        self.closed = True


def devices(audio, default="mic-b"):
    return audio.CoreAudioBackend([
        dict(id="mic-a", name="USB", inputs=1, outputs=0, default_input=default == "mic-a", default_output=False),
        dict(id="mic-b", name=" USB ", inputs=1, outputs=0, default_input=default == "mic-b", default_output=False),
        dict(id="hdmi-a", name="Monitor", inputs=0, outputs=1, default_input=False, default_output=False),
        dict(id="hdmi-b", name="Monitor", inputs=0, outputs=1, default_input=False, default_output=True),
    ])


def capture(audio, **kwargs):
    return audio.CoreAudioCapture(sample_rate=48000, channels=1, frame_samples=480, **kwargs)


@pytest.mark.parametrize("rate", [16000, 24000, 44100, 48000, 96000])
def test_preserves_synchrony_and_waveform_across_10ms_boundaries(monkeypatch, audio, rate):
    opened = []
    stream = Stream(rate)

    def open_stream(mic_uid, speaker_uid):
        opened.append((mic_uid, speaker_uid))
        return stream

    monkeypatch.setattr(audio, "_open_stream", open_stream)
    monkeypatch.setattr(audio, "device_snapshot", lambda: devices(audio))
    with capture(audio, audio_device_mode="manual", microphone_id="mic-b", microphone_name="USB",
                 speaker_loopback_id="hdmi-b", speaker_loopback_name="Monitor") as source:
        pairs = [source.read_frame_pair() for _ in range(100)]
    assert opened == [("mic-b", "hdmi-b")]
    assert stream.closed
    assert all(a.shape == b.shape == (480, 1) for a, b in pairs)
    reference, microphone = [np.concatenate(samples)[:, 0] for samples in zip(*pairs)]
    np.testing.assert_allclose(microphone, -2 * reference, atol=1e-6)
    expected = 0.1 * np.sin(2 * np.pi * 600 * np.arange(48000) / 48000)
    np.testing.assert_allclose(reference[100:], expected[100:], atol=1e-4)


def test_tap_failure_opens_the_same_mic_and_never_retries_permission_denial(monkeypatch, audio):
    opened = []
    invalid = Stream(failed=True)

    def open_stream(mic_uid, speaker_uid):
        opened.append((mic_uid, speaker_uid))
        return invalid if speaker_uid else Stream()

    monkeypatch.setattr(audio, "_open_stream", open_stream)
    monkeypatch.setattr(audio, "device_snapshot", lambda: devices(audio))
    with capture(audio) as source:
        reference, microphone = source.read_frame_pair()
        assert np.max(np.abs(microphone)) > 0.15
        assert not reference.any()
    assert invalid.closed
    assert opened == [("mic-b", "hdmi-b"), ("mic-b", None)]

    def deny(mic_uid, speaker_uid):
        opened.append((mic_uid, speaker_uid))
        raise PermissionError("Permission denied")

    opened.clear()
    monkeypatch.setattr(audio, "_open_stream", deny)
    with pytest.raises(PermissionError):
        with capture(audio):
            pytest.fail("mic permission errors must fail before ready")
    assert opened == [("mic-b", "hdmi-b")]


def test_manual_mode_never_switches_to_a_different_microphone(monkeypatch, audio):
    monkeypatch.setattr(audio, "device_snapshot", lambda: devices(audio))
    monkeypatch.setattr(audio, "_open_stream", lambda *_: pytest.fail("unselected device opened"))
    with pytest.raises(RuntimeError, match="microphone"):
        with capture(audio, audio_device_mode="manual", microphone_id="missing"):
            pass


def test_default_route_reopens_and_closes_old_stream(monkeypatch, audio):
    selected = "mic-b"
    opened = []

    def open_stream(mic_uid, speaker_uid):
        stream = Stream()
        opened.append((mic_uid, speaker_uid, stream))
        return stream

    monkeypatch.setattr(audio, "device_snapshot", lambda: devices(audio, selected))
    monkeypatch.setattr(audio, "_open_stream", open_stream)
    changes = []
    with capture(audio, on_route_changed=lambda: changes.append(True)) as source:
        opened[0][2].changed = True
        selected = "mic-a"
        for _ in range(110):
            source.read_frame_pair()
        assert [(mic, speaker) for mic, speaker, _ in opened] == [("mic-b", "hdmi-b"), ("mic-a", "hdmi-b")]
        assert opened[0][2].closed
        assert not opened[1][2].closed
    assert opened[1][2].closed
    assert changes == [True]


def test_no_soundcard_import_required_for_macos_sidecar():
    import os
    from pathlib import Path
    import subprocess

    code = """
import sys
sys.modules['soundcard'] = None
from audio_aec_sidecar.pipeline import capture_factory_for_profile
from audio_aec_poc.session_transport import CaptureProfile
assert capture_factory_for_profile(CaptureProfile.MACOS_CORE_AUDIO).__name__ == 'CoreAudioCapture'
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).parents[1] / "src"), env.get("PYTHONPATH", "")])
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr


def test_development_host_without_usage_description_keeps_assistant_only_reference(
    monkeypatch, tmp_path, audio
):
    import plistlib

    host_plist = tmp_path / "Electron.app" / "Contents" / "Info.plist"
    host_plist.parent.mkdir(parents=True)
    host_plist.write_bytes(plistlib.dumps({"NSMicrophoneUsageDescription": "Voice"}))
    monkeypatch.setenv("NEARMATE_AUDIO_HOST_PLIST", str(host_plist))
    monkeypatch.setattr(audio, "device_snapshot", lambda: devices(audio))
    opened = []

    def open_stream(mic, speaker):
        opened.append((mic, speaker))
        return Stream()

    monkeypatch.setattr(audio, "_open_stream", open_stream)
    with capture(audio):
        pass
    assert opened == [("mic-b", None)]
    host_plist.write_bytes(plistlib.dumps({
        "NSMicrophoneUsageDescription": "Voice", "NSAudioCaptureUsageDescription": "Echo cancellation"
    }, fmt=plistlib.FMT_BINARY))
    with capture(audio):
        pass
    assert opened[-1] == ("mic-b", "hdmi-b")


def test_usb_unplug_during_blocking_read_recovers_without_replacing_livekit_track(monkeypatch, audio):
    first, second = Stream(), Stream(rate=44100)
    selected = "mic-b"
    changes = []

    opened = []

    def open_stream(mic, _speaker):
        opened.append(mic)
        return first if mic == "mic-b" else second

    monkeypatch.setattr(audio, "device_snapshot", lambda: devices(audio, selected))
    monkeypatch.setattr(audio, "_open_stream", open_stream)
    with capture(audio, on_route_changed=lambda: changes.append("changed")) as source:
        source.read_frame_pair()
        first.failed = True
        selected = "mic-a"
        reference, mic = source.read_frame_pair()
        assert first.closed
        assert not second.closed
        assert mic.shape == reference.shape == (480, 1)
        assert np.max(mic) > 0.1
        assert changes == ["changed"]
        # Continuous failures must reach the supervisor's backoff instead of spinning.
        second.failed = True
        with pytest.raises(OSError):
            for _ in range(20):
                source.read_frame_pair()
    assert second.closed
    assert opened == ["mic-b", "mic-a"]
