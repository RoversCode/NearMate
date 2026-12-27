"""Validate the macOS sidecar with synthetic frames and local LiveKit SDK objects."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
from audio_aec_poc import macos_capture
from audio_aec_poc.session_transport import CaptureProfile
from audio_aec_sidecar import main, pipeline
from audio_aec_sidecar.config import SidecarConfig
from livekit import rtc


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
async def test_assistant_reference_consumes_only_fresh_assistant_audio_and_closes(monkeypatch):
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
        assert fallback.read_frame() == silence
        room.emit("track_subscribed", assistant, SimpleNamespace(name="clean-mic"), None)
        await asyncio.sleep(0)
        assert fallback.read_frame() == silence
        room.emit("track_subscribed", assistant, SimpleNamespace(name="assistant-audio"), None)
        await asyncio.sleep(0)
        assert fallback.read_frame() == samples[-3]
        # A new output route must not replay queued audio from the old route.
        fallback.reset()
        assert fallback.read_frame() == silence
        room.emit("track_unsubscribed", assistant, None, None)
        await asyncio.sleep(0)
        assert closed == [True]
        room.emit("track_subscribed", assistant, SimpleNamespace(name="assistant-audio"), None)
        await asyncio.sleep(0)
        assert fallback.read_frame() == samples[-3]
    finally:
        await fallback.aclose()
    assert closed == [True, True]


@pytest.mark.asyncio
async def test_downlink_recovers_after_a_stream_error_without_republishing(monkeypatch):
    from audio_aec_sidecar.assistant_reference import AssistantReference

    room = rtc.Room()
    resumed = asyncio.Event()
    packet = b"\x01\x02" * 480
    opens = 0

    class Stream:
        def __init__(self, track, **kwargs):
            nonlocal opens
            opens += 1
            if opens == 1:
                raise RuntimeError("temporary decoder failure")

        async def __aiter__(self):
            yield SimpleNamespace(frame=SimpleNamespace(data=packet))
            resumed.set()
            await asyncio.Event().wait()

        async def aclose(self):
            pass

    monkeypatch.setattr(rtc, "AudioStream", Stream)
    reference = AssistantReference(room, sample_rate=48000)
    try:
        assert reference.read_frame() == bytes(960)
        track = SimpleNamespace(kind=rtc.TrackKind.KIND_AUDIO)
        room.emit("track_subscribed", track, SimpleNamespace(name="assistant-audio"), None)
        await asyncio.wait_for(resumed.wait(), timeout=2)
        assert reference.read_frame() == packet
        assert opens == 2
    finally:
        await reference.aclose()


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
        assistant_reference=SimpleNamespace(read_frame=lambda: reference, reset=lambda: None),
    )
    assert capture_args[0]["microphone_id"] == "usb"
    assert capture_args[0]["speaker_loopback_id"] == "hdmi"
    assert capture_args[0]["sample_rate"] == 48000
    assert apm_inputs == [bytes(960), reference] * 101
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
async def test_native_tap_keeps_downlink_available_across_route_changes(monkeypatch):
    from audio_aec_sidecar.assistant_reference import AssistantReference
    from audio_aec_sidecar.macos_aec import MacEchoCanceller

    room = rtc.Room()
    track = SimpleNamespace(kind=rtc.TrackKind.KIND_AUDIO)

    def reject_subscription_change(_):
        pytest.fail("sidecar must not unsubscribe on a transient tap signal")

    assistant = SimpleNamespace(name="assistant-audio", track=track, set_subscribed=reject_subscription_change)
    other = SimpleNamespace(name="clean-mic", track=None, set_subscribed=reject_subscription_change)
    room._remote_participants["backend"] = SimpleNamespace(track_publications={"a": assistant, "b": other})
    signals = asyncio.Queue()

    class Stream:
        def __init__(self, source, **kwargs):
            assert source is track

        async def __aiter__(self):
            while True:
                yield SimpleNamespace(frame=SimpleNamespace(data=await signals.get()))

        async def aclose(self):
            pass

    class ExactEcho:
        def process_frame(self, reference, mic):
            return bytes(len(mic)) if mic == reference else mic

    monkeypatch.setattr(rtc, "AudioStream", Stream)
    fallback = AssistantReference(room, sample_rate=48000)
    aec = MacEchoCanceller(fallback, ExactEcho)
    physical = b"\x00\x01" * 480
    downlink = np.random.default_rng(8).integers(-1600, 1600, size=480, dtype="<i2").tobytes()
    silence = bytes(960)
    try:
        for _ in range(2):
            assert aec.process_frame(physical, physical) == silence
            for _ in range(5):
                assert aec.process_frame(silence, silence) == silence
            signals.put_nowait(downlink)
            await asyncio.sleep(0)
            assert aec.process_frame(silence, downlink) == silence
            assert aec.selected_reference == downlink
            for _ in range(15):
                clean = aec.process_frame(physical, physical)
            assert clean == silence
            assert aec.selected_reference == physical
            aec.reset()
    finally:
        await fallback.aclose()


def test_overlapping_speech_does_not_switch_paths_on_small_level_differences():
    from audio_aec_sidecar.macos_aec import MacEchoCanceller

    def frame(amplitude):
        return np.full(480, amplitude, dtype="<i2").tobytes()

    tap = frame(2000)
    downlink = np.random.default_rng(5).integers(-4000, 4000, size=480, dtype="<i2").tobytes()
    source = SimpleNamespace(read_frame=lambda: downlink, reset=lambda: None)

    class Residual:
        def process_frame(self, ref, mic):
            return system_clean if ref == tap else assistant_clean

    aec = MacEchoCanceller(source, Residual)
    for system_clean, assistant_clean, expected in [
        (frame(500), frame(10), downlink),   # System reference fails.
        (frame(900), frame(1000), downlink),  # Similar near speech on both paths.
        (frame(1000), frame(900), downlink),
        (frame(10), frame(500), tap),         # System clearly wins again.
        (frame(1000), frame(900), tap),
    ]:
        for _ in range(20):
            aec.process_frame(tap, downlink)
        assert aec.selected_reference == expected


def test_a_past_echo_match_cannot_keep_suppressing_unrelated_speech():
    from audio_aec_sidecar.macos_aec import MacEchoCanceller

    rng = np.random.default_rng(22)
    silence = bytes(960)
    source = SimpleNamespace(read_frame=lambda: downlink, reset=lambda: None)

    class Suppressor:
        def process_frame(self, ref, mic):
            return silence if ref != silence else mic

    aec = MacEchoCanceller(source, Suppressor)
    for _ in range(10):
        downlink = rng.integers(-4000, 4000, size=480, dtype="<i2").tobytes()
        clean = aec.process_frame(silence, downlink)
    assert clean == silence
    # Playout continues but the microphone now picks up only near-end sound.
    for _ in range(50):
        downlink = rng.integers(-4000, 4000, size=480, dtype="<i2").tobytes()
        near = rng.integers(-1500, 1500, size=480, dtype="<i2").tobytes()
        clean = aec.process_frame(silence, near)
    assert clean == near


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
