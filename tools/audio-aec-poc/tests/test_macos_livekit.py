"""Validate the macOS sidecar with synthetic frames and local LiveKit SDK objects."""

import asyncio
from types import SimpleNamespace

from livekit import rtc
import numpy as np
import pytest

from audio_aec_poc import macos_capture
from audio_aec_poc.session_transport import CaptureProfile
from audio_aec_sidecar import main, pipeline
from audio_aec_sidecar.config import SidecarConfig


def config(**kwargs):
    return SidecarConfig("ws://localhost", "ignored", "room", "mac-aec", 1, **kwargs)


@pytest.mark.asyncio
async def test_ready_only_after_hardware_has_supplied_a_frame_and_apm_is_enabled(monkeypatch):
    events = []
    room = rtc.Room()

    async def connect(*args):
        events.append("connect")

    async def publish_track(*args):
        events.append("track")

    async def disconnect():
        events.append("disconnect")

    async def pipeline_stub(*args, **kwargs):
        assert kwargs["use_aec"] is True
        assert kwargs["capture_factory"] is macos_capture.CoreAudioCapture
        assert kwargs["assistant_reference"] is not None
        events.append("capture")
        kwargs["on_capture_ready"]()
        return pipeline.SidecarPipelineResult(0, "done")

    monkeypatch.setattr(main, "detect_capture_profile", lambda: CaptureProfile.MACOS_CORE_AUDIO)
    monkeypatch.setattr(room, "connect", connect)
    monkeypatch.setattr(room, "disconnect", disconnect)
    monkeypatch.setattr(room, "_local_participant", SimpleNamespace(publish_track=publish_track))
    monkeypatch.setattr(main.rtc, "Room", lambda: room)
    monkeypatch.setattr(main.rtc, "AudioSource", lambda *args: object())
    monkeypatch.setattr(main.rtc, "LocalAudioTrack", SimpleNamespace(create_audio_track=lambda *_: object()))
    monkeypatch.setattr(main, "run_sidecar_pipeline_once", pipeline_stub)
    monkeypatch.setattr(main, "emit_ready_event", lambda **kw: events.append("ready"))
    await main.run_from_config(config())
    assert events == ["connect", "track", "capture", "ready", "disconnect"]


@pytest.mark.asyncio
async def test_silent_system_tap_uses_only_assistant_audio_and_stops_when_tap_is_active(monkeypatch):
    from audio_aec_sidecar.assistant_reference import AssistantReference

    room = rtc.Room()
    closed = []
    silence = bytes(960)
    assistant = SimpleNamespace(kind=rtc.TrackKind.KIND_AUDIO)
    samples = [bytes([i]) * 960 for i in range(1, 12)]

    class SyntheticStream:
        def __init__(self, track, **options):
            assert track is assistant
            assert options["sample_rate"] == 48000 and options["frame_size_ms"] == 10

        async def __aiter__(self):
            for sample in samples:
                yield SimpleNamespace(frame=SimpleNamespace(data=sample))
            await asyncio.Event().wait()

        async def aclose(self):
            closed.append(True)

    monkeypatch.setattr(rtc, "AudioStream", SyntheticStream)
    fallback = AssistantReference(room, sample_rate=48000)
    try:
        assert fallback.select(silence) == silence
        room.emit("track_subscribed", assistant, SimpleNamespace(name="clean-mic"), None)
        await asyncio.sleep(0)
        assert fallback.select(silence) == silence
        room.emit("track_subscribed", assistant, SimpleNamespace(name="assistant-audio"), None)
        await asyncio.sleep(0)
        assert fallback.select(silence) in samples[-3:]
        physical = b"\x10\x12" * 480
        assert fallback.select(physical) == physical
        assert fallback.select(silence) == silence
        await asyncio.sleep(0)
        assert closed
        # A newly selected headset may have no usable system tap.
        fallback.reset()
        assert fallback.select(silence) == silence
        room.emit("track_subscribed", assistant, SimpleNamespace(name="assistant-audio"), None)
        await asyncio.sleep(0)
        assert fallback.select(silence) in samples[-3:]
    finally:
        await fallback.aclose()


@pytest.mark.asyncio
async def test_mac_pipeline_preserves_input_choice_and_continuous_output(monkeypatch):
    capture_args = []
    chunks = []
    apm_inputs = []
    reference = b"\x01\x02" * 480

    class Capture:
        def __init__(self, **kwargs):
            capture_args.append(kwargs)
            self.index = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read_frame_pair(self):
            t = np.arange(self.index, self.index + 480)[:, None] / 48000
            self.index += 480
            waveform = 0.5 * np.sin(2 * np.pi * 732 * t) + 0.2 * np.sin(2 * np.pi * 10000 * t)
            return np.zeros_like(waveform), waveform.astype(np.float32)

    class IdentityApm:
        def __init__(self, **kwargs):
            pass

        def process_frame(self, ref, mic):
            apm_inputs.append(ref)
            return mic

    class Publisher:
        async def publish_pcm16(self, data):
            chunks.append(data)

    monkeypatch.setattr(pipeline, "CoreAudioCapture", Capture)
    await pipeline.run_sidecar_pipeline_once(
        config(warmup_seconds=0.01, audio_device_mode="manual", microphone_id="usb", speaker_loopback_id="hdmi"),
        Publisher(), frame_count=100, aec_factory=IdentityApm,
        capture_profile_detector=lambda: CaptureProfile.MACOS_CORE_AUDIO,
        assistant_reference=SimpleNamespace(select=lambda pcm: reference, reset=lambda: None),
    )
    assert capture_args[0]["microphone_id"] == "usb"
    assert capture_args[0]["speaker_loopback_id"] == "hdmi"
    assert capture_args[0]["sample_rate"] == 48000
    assert apm_inputs == [reference] * 101
    assert len(chunks) == 100 and all(len(data) == 320 for data in chunks)
    output = np.frombuffer(b"".join(chunks), dtype="<i2") / 32767
    # The continuous 193-tap decimator introduces exactly 2 ms of linear-phase delay.
    expected = 0.5 * np.sin(2 * np.pi * 732 * ((np.arange(16000) - 32) / 16000 + 0.01))
    np.testing.assert_allclose(output[80:], expected[80:], atol=0.0003)


def test_poc_uses_core_audio_without_opening_wasapi(monkeypatch, tmp_path):
    from audio_aec_poc import pipeline as poc

    class SyntheticCapture:
        def __init__(self, **kwargs):
            self.device_info = macos_capture.DeviceInfo("synthetic", "synthetic")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read_frame_pair(self):
            return np.zeros((480, 1), np.float32), np.zeros((480, 1), np.float32)

    class Processor:
        def __init__(self, **kwargs):
            pass

        def process_frame(self, ref, mic):
            return mic

    monkeypatch.setattr(poc, "detect_capture_profile", lambda: CaptureProfile.MACOS_CORE_AUDIO, raising=False)
    monkeypatch.setattr(poc, "CoreAudioCapture", SyntheticCapture, raising=False)
    # Prevent any attempt to touch a real microphone if the old default is still bound.
    monkeypatch.setattr(poc.SoundcardCapture, "__init__", lambda *_args, **_kwargs: pytest.fail("WASAPI used"))
    result = poc.run_capture_pipeline(
        poc.PipelineConfig(duration_seconds=0.01, warmup_seconds=0.0, output_dir=tmp_path), aec_factory=Processor
    )
    assert result.frames_processed == 1


@pytest.mark.asyncio
async def test_native_tap_suspends_unneeded_assistant_subscription_and_restores_it_on_route_change():
    from audio_aec_sidecar.assistant_reference import AssistantReference

    subscriptions = []
    room = rtc.Room()
    assistant = SimpleNamespace(name="assistant-audio", track=None, set_subscribed=subscriptions.append)
    other = SimpleNamespace(name="clean-mic", track=None, set_subscribed=lambda *_: pytest.fail("unrelated track"))
    room._remote_participants["backend"] = SimpleNamespace(track_publications={"a": assistant, "b": other})
    fallback = AssistantReference(room, sample_rate=48000)
    physical = b"\x00\x01" * 480
    try:
        assert fallback.select(physical) == physical
        assert fallback.select(physical) == physical
        assert subscriptions == [False]
        fallback.reset()
        assert subscriptions == [False, True]
    finally:
        await fallback.aclose()


@pytest.mark.asyncio
async def test_mac_stop_finishes_current_frame_and_finalizes_debug_recording(monkeypatch, tmp_path):
    import json
    import signal
    import sys
    import wave

    events = []
    handlers = {signal.SIGTERM: signal.SIG_DFL}

    def install_handler(sig, handler):
        previous = handlers[sig]
        handlers[sig] = handler
        return previous

    class Capture:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("closed")

        def read_frame_pair(self):
            return np.zeros((480, 1), np.float32), np.full((480, 1), 0.1, np.float32)

    class IdentityApm:
        def __init__(self, **kwargs):
            pass

        def process_frame(self, _ref, mic):
            return mic

    class Publisher:
        async def publish_pcm16(self, _data):
            events.append("published")
            assert callable(handlers[signal.SIGTERM]), "SIGTERM would terminate without draining Core Audio"
            handlers[signal.SIGTERM](signal.SIGTERM, None)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(signal, "signal", install_handler)
    monkeypatch.setattr(pipeline, "CoreAudioCapture", Capture)
    result = await pipeline.run_sidecar_pipeline_once(
        config(warmup_seconds=0.0, debug_output_dir=tmp_path),
        Publisher(), frame_count=None, aec_factory=IdentityApm,
        capture_profile_detector=lambda: CaptureProfile.MACOS_CORE_AUDIO,
        parent_alive=lambda: len(events) < 2,
    )
    assert result.stop_reason == "stop_requested"
    assert events == ["published", "closed"]
    assert handlers[signal.SIGTERM] == signal.SIG_DFL
    folder = next(tmp_path.iterdir())
    assert json.loads((folder / "diagnostics.json").read_text())["frames_published"] == 1
    with wave.open(str(folder / "mic_clean.wav"), "rb") as wav:
        assert wav.getnframes() == 160
