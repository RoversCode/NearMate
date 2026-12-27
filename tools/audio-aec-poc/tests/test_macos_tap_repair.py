"""The macOS tap can break without an error, route change or microphone outage."""

import threading
import time

import numpy as np
import pytest
from audio_aec_poc import macos_capture as audio


class Stream:
    sample_rate = 48000

    def __init__(self, gap=0, period=512, *, ready=None, fail=False):
        self.gap = gap
        self.period = period
        self.ready = ready
        self.fail = fail
        self.closed = 0
        self.reads = 0
        self.changed = False
        self.started = threading.Event()

    def read_into(self, pair):
        assert not self.closed
        self.started.set()
        if self.ready is not None:
            assert self.ready.wait(timeout=2)
        if self.fail:
            raise OSError("replacement did not start")
        pos = np.arange(len(pair)) + self.reads * len(pair)
        self.reads += 1
        # After a late output callback, a fixed part of each HAL block is
        # missing from the tap, even though the mic and both routes are live.
        pair[:, 0] = 0.045 * np.sin(2 * np.pi * 853 * pos / self.sample_rate)
        if self.reads > 30:
            pair[(pos + 159) % self.period < self.gap, 0] = 0
        pair[:, 1] = 0.03125

    def route_changed(self, *, follow_default):
        return self.changed

    def close(self):
        self.closed += 1


def setup_route(monkeypatch, *streams, **options):
    devices = audio.CoreAudioBackend([
        {"id": "mic", "name": "Mic", "inputs": 1, "outputs": 0, "default_input": True, "default_output": False},
        {"id": "out", "name": "Out", "inputs": 0, "outputs": 1, "default_input": False, "default_output": True},
    ])
    opened = []

    def open_stream(mic, speaker):
        opened.append((mic, speaker))
        stream = streams[len(opened) - 1]
        if isinstance(stream, Exception):
            raise stream
        return stream

    monkeypatch.setattr(audio, "device_snapshot", lambda: devices)
    monkeypatch.setattr(audio, "host_supports_taps", lambda: True)
    monkeypatch.setattr(audio, "_open_stream", open_stream)
    capture = audio.CoreAudioCapture(48000, 1, 480, **options)
    return capture, opened


def read(capture, frames):
    for _ in range(frames):
        reference, mic = capture.read_frame_pair()
        assert mic.shape == reference.shape == (480, 1)
        assert np.all(mic == 0.03125)
    return reference


def finish_repair(capture, previous):
    deadline = time.monotonic() + 1
    while not previous.closed and time.monotonic() < deadline:
        read(capture, 1)
        time.sleep(0.001)
    assert previous.closed == 1


@pytest.mark.parametrize(("gap", "period"), [(100, 512), (334, 512), (232, 256), (420, 1024)])
def test_periodic_holes_repair_the_same_route_without_stalling_the_mic(monkeypatch, gap, period):
    ready = threading.Event()
    previous, new = Stream(gap, period), Stream(ready=ready)
    resets = []
    capture, opened = setup_route(monkeypatch, previous, new, on_route_changed=lambda: resets.append(1))
    try:
        with capture:
            read(capture, 60)
            assert new.started.wait(0.25), "tap loss went unnoticed on an unchanged device"
            count = previous.reads
            read(capture, 20)
            assert previous.reads == count + 20 and not previous.closed
            ready.set()
            finish_repair(capture, previous)
            assert np.count_nonzero(read(capture, 50)) >= 478
            assert capture.microphone_diagnostics["tap_recoveries"] == 1
    finally:
        ready.set()
    assert new.closed == 1
    assert opened == [("mic", "out")] * 2
    assert not resets, "same-route tap repair must keep the downlink filter warm"


def test_long_pause_does_not_trigger_a_repair_until_echo_is_audible(monkeypatch):
    echo = False
    previous, new = Stream(512), Stream()
    capture, opened = setup_route(monkeypatch, previous, new, assistant_echo_detected=lambda: echo)
    with capture:
        read(capture, 5600)
        assert len(opened) == 1
        echo = True
        read(capture, 40)
        assert new.started.wait(0.25)
        finish_repair(capture, previous)
        assert np.max(read(capture, 10)) > 0.04
    assert len(opened) == 2


@pytest.mark.parametrize("tail_frames", [9, 25])
def test_healthy_playout_echo_tail_does_not_reopen_the_tap(monkeypatch, tail_frames):
    # Sound reaches the mic after its tap frame. The waveform correlation can
    # remain high even after the last sample on a perfectly healthy output.
    echo = False
    stream = Stream(512)
    capture, opened = setup_route(monkeypatch, stream, Stream(), assistant_echo_detected=lambda: echo)
    with capture:
        read(capture, 30)
        echo = True
        read(capture, tail_frames)
        echo = False
        read(capture, 200)
    assert opened == [("mic", "out")]


def test_replacement_failure_keeps_old_mic_and_limits_retries(monkeypatch):
    old, broken = Stream(260), Stream(fail=True)
    capture, opened = setup_route(monkeypatch, old, broken)
    with capture:
        read(capture, 70)
        assert broken.started.wait(0.25)
        read(capture, 280)
        assert not old.closed
    assert len(opened) == 2 and old.closed == broken.closed == 1


def test_normal_silence_and_short_dropouts_do_not_churn_the_route(monkeypatch):
    stream = Stream()
    capture, opened = setup_route(monkeypatch, stream)
    with capture:
        read(capture, 60)
        for gap in [512, 24, 512, 200, 0, 512, 0]:
            stream.gap = gap
            read(capture, 3)
        stream.gap = 0
        read(capture, 300)
    assert len(opened) == 1


def test_never_audible_tap_does_not_retry_permission_or_change_manual_mic(monkeypatch):
    silent = Stream(512)
    silent.reads = 100
    capture, opened = setup_route(
        monkeypatch, silent, audio_device_mode="manual", microphone_id="mic",
        speaker_loopback_id="out", assistant_echo_detected=lambda: True,
    )
    with capture:
        read(capture, 1000)
    assert opened == [("mic", "out")]


def test_repair_does_not_override_an_intervening_route_change(monkeypatch):
    ready = threading.Event()
    old, stale, selected = Stream(320), Stream(ready=ready), Stream()
    resets = []
    capture, opened = setup_route(
        monkeypatch, old, stale, selected, on_route_changed=lambda: resets.append(True),
    )
    with capture:
        read(capture, 70)
        assert stale.started.wait(0.25)
        old.changed = True
        ready.set()
        read(capture, 60)
        assert selected.reads and old.closed == stale.closed == 1
        assert not selected.closed
    assert len(opened) == 3 and resets == [True] and selected.closed == 1


def test_unadopted_stream_is_closed_on_shutdown(monkeypatch):
    old, candidate = Stream(210), Stream()
    capture, _ = setup_route(monkeypatch, old, candidate)
    with capture:
        for _ in range(60):
            read(capture, 1)
            if candidate.started.wait(0.001):
                break
        assert candidate.started.is_set()
    assert old.closed == candidate.closed == 1


def test_repair_permission_error_keeps_mic_and_stops_retries(monkeypatch):
    old = Stream(200)
    capture, opened = setup_route(monkeypatch, old, PermissionError("access denied"))
    with capture:
        read(capture, 1300)
        assert not old.closed
    assert opened == [("mic", "out")] * 2 and old.closed == 1


def test_mic_only_device_check_never_opens_a_tap(monkeypatch):
    old = Stream(100)
    capture, opened = setup_route(monkeypatch, old, microphone_only=True)
    with capture:
        assert not read(capture, 200).any()
    assert opened == [("mic", None)]


def test_a_replacement_still_returning_silence_can_recover(monkeypatch):
    old, second, third = Stream(512), Stream(512), Stream()
    second.reads = 100  # Probe succeeds but this tap still returns silence.
    capture, opened = setup_route(monkeypatch, old, second, third, assistant_echo_detected=lambda: True)
    with capture:
        read(capture, 90)
        assert second.started.wait(0.25)
        finish_repair(capture, old)
        read(capture, 200)
        assert len(opened) == 2
        read(capture, 500)
        assert third.started.wait(0.25)
        finish_repair(capture, second)
        assert np.max(read(capture, 5)) > 0.04
    assert len(opened) == 3 and third.closed == 1


def test_sub_pcm16_noise_does_not_hide_a_missing_reference():
    from audio_aec_poc.macos_tap import TapMonitor

    monitor = TapMonitor(48000)
    for _ in range(20):
        assert monitor.observe(np.full(480, 0.1, "f"), False) is None
    # Every sample here becomes zero at the actual APM input.
    quiet = np.full(480, 0.5 / 32767, "f")
    assert [monitor.observe(quiet, True) for _ in range(40)][-1] == "missing_playback"
