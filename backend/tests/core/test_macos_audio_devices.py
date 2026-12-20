"""Use fake HAL streams only. Listing devices must not request audio access."""

import base64
from io import BytesIO
import sys
import wave

import numpy as np
import pytest

from audio_aec_poc import macos_capture


def test_audio_device_enum_can_load_without_desktop_agent(monkeypatch):
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)
    from companion.core import audio_devices

    assert audio_devices.AudioDeviceProbeService


@pytest.fixture
def core_audio(monkeypatch):
    from companion.core import audio_devices

    monkeypatch.setattr(audio_devices, "detect_capture_profile", lambda: audio_devices.CaptureProfile.MACOS_CORE_AUDIO)
    snapshot = macos_capture.CoreAudioBackend([
        dict(id="headset", name=" BT耳机 ", inputs=1, outputs=1, default_input=False, default_output=True),
        dict(id="built-in", name="内建麦克风", inputs=1, outputs=0, default_input=True, default_output=False),
    ])
    monkeypatch.setattr(macos_capture, "device_snapshot", lambda: snapshot)
    monkeypatch.setattr(macos_capture, "_open_stream", lambda *_: pytest.fail("Enumeration opened a microphone"))
    monkeypatch.setattr(audio_devices, "_load_sounddevice_module", lambda: pytest.fail("PortAudio imported"))
    return snapshot


@pytest.mark.parametrize("permission, status", [(1, "available"), (0, "unknown"), (-1, "permission_or_busy")])
def test_core_audio_list_is_read_only_and_uses_macos_permissions(monkeypatch, core_audio, permission, status):
    from companion.core.audio_devices import AudioDeviceProbeService

    monkeypatch.setattr(core_audio, "microphone_permission", lambda: permission)
    result = AudioDeviceProbeService().inspect_devices(selection={"mode": "system_default"})
    assert result["capture_backend"] == "core_audio"
    assert [(d["id"], d["is_default"]) for d in result["microphones"]] == [
        ("headset", False), ("built-in", True)
    ]
    assert all(d["status"] == status for d in result["microphones"])
    assert result["speaker_loopbacks"][0]["name"] == "BT耳机"
    assert result["speaker_loopbacks"][0]["is_default"]
    assert result["speaker_loopbacks"][0]["status"] == "unknown"
    if permission < 0:
        assert "系统设置" in result["microphones"][0]["error_message"]
        assert "Windows" not in result["microphones"][0]["error_message"]


def test_three_second_device_test_opens_only_selected_mic_and_returns_continuous_wav(monkeypatch, core_audio):
    from companion.core.audio_devices import AudioDeviceProbeService

    calls = []

    class SyntheticStream:
        sample_rate = 44100
        index = 0

        def read_into(self, buffer):
            t = np.arange(self.index, self.index + len(buffer)) / self.sample_rate
            self.index += len(buffer)
            buffer[:, 0] = 0
            buffer[:, 1] = 0.25 * np.sin(2 * np.pi * 440 * t)

        def route_changed(self, **kwargs):
            return False

        def close(self):
            calls.append("closed")

    def open_stream(mic, reference):
        calls.append((mic, reference))
        return SyntheticStream()

    monkeypatch.setattr(macos_capture, "_open_stream", open_stream)
    result = AudioDeviceProbeService().test_microphone(microphone_id="headset")
    assert calls == [("headset", None), "closed"]
    assert result["duration_ms"] == 3000 and result["level_status"] == "good"
    with wave.open(BytesIO(base64.b64decode(result["audio_wav_b64"])), "rb") as wav:
        assert wav.getframerate() == 48000 and wav.getnchannels() == 1
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2") / 32767
    assert len(samples) == 144000
    expected = 0.25 * np.sin(2 * np.pi * 440 * np.arange(len(samples)) / 48000)
    np.testing.assert_allclose(samples[100:], expected[100:], atol=0.0001)
