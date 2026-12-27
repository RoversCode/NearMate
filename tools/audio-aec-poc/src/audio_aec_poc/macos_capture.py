"""Core Audio input and echo reference for both the sidecar and device tests."""

from __future__ import annotations

import ctypes
import json
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Self

import numpy as np
import soxr

from audio_aec_poc.devices import DeviceInfo, _emit_device_diagnostic
from audio_aec_poc.macos_audio import host_supports_taps, load_library
from audio_aec_poc.macos_tap import TapMonitor


@dataclass(frozen=True)
class CoreAudioDevice:
    # A persistent device UID, never the short-lived HAL object number or a PortAudio index.
    id: str
    name: str
    is_default: bool
    isloopback: bool


class CoreAudioBackend:
    """One read-only HAL snapshot for a settings request or capture attempt."""

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.microphones = [
            CoreAudioDevice(d["id"], d["name"].strip(), d["default_input"], False)
            for d in records if d["inputs"]
        ]
        self.speakers = [
            CoreAudioDevice(d["id"], d["name"].strip(), d["default_output"], True)
            for d in records if d["outputs"]
        ]

    def default_microphone(self) -> CoreAudioDevice | None:
        return next((d for d in self.microphones if d.is_default), None)

    def default_speaker(self) -> CoreAudioDevice | None:
        return next((d for d in self.speakers if d.is_default), None)

    def all_microphones(self, *, include_loopback: bool) -> list[CoreAudioDevice]:
        return self.microphones + self.speakers if include_loopback else self.microphones

    def all_speaker_loopbacks(self) -> list[CoreAudioDevice]:
        return self.speakers

    def microphone_permission(self) -> int:
        return load_library().nm_mic_permission()


def device_snapshot() -> CoreAudioBackend:
    lib = load_library()
    data = lib.nm_devices()
    if not data:
        raise OSError("Core Audio device enumeration failed.")
    try:
        return CoreAudioBackend(json.loads(ctypes.string_at(data)))
    finally:
        lib.nm_free(data)


def _selected(devices: list[CoreAudioDevice], uid: str | None, name: str | None) -> CoreAudioDevice | None:
    exact = next((device for device in devices if device.id == uid), None)
    if exact or not name:
        return exact
    return next((device for device in devices if device.name == name.strip()), None)


class _HALStream:
    def __init__(self, microphone: str, speaker: str | None) -> None:
        self._lib = load_library()
        rate = ctypes.c_double()
        status = ctypes.c_int()
        self._handle = self._lib.nm_open(
            microphone.encode(), speaker.encode() if speaker else None, ctypes.byref(rate), ctypes.byref(status)
        )
        if not self._handle:
            if status.value == -1:
                raise PermissionError("Microphone permission denied.")
            raise OSError(f"Core Audio could not open input ({status.value}).")
        self.sample_rate = rate.value

    def close(self) -> None:
        if self._handle:
            self._lib.nm_close(self._handle)
            self._handle = None

    def read_into(self, pair: np.ndarray) -> None:
        status = self._lib.nm_read(self._handle, pair.ctypes.data, len(pair))
        if status:
            raise OSError(f"Core Audio input interrupted ({status}).")

    def route_changed(self, *, follow_default: bool) -> bool:
        return self._lib.nm_route_changed(self._handle, follow_default)


def _open_stream(microphone: str, speaker: str | None) -> _HALStream:
    return _HALStream(microphone, speaker)


def _prepare_replacement(
    mic: str, speaker: str, current: _HALStream, follow: bool,
) -> _HALStream:
    """Open the exact same pair in parallel. Never fall back to a different mic."""
    stream = _open_stream(mic, speaker)
    if stream is current:
        raise OSError("Core Audio did not create a new capture stream.")
    try:
        if stream.sample_rate != current.sample_rate:
            raise OSError("Core Audio sample rate changed during tap repair.")
        # Wait for actual input, not just a successful AudioDeviceStart. The
        # old stream is still publishing these samples, so discard the probe.
        stream.read_into(np.empty((round(stream.sample_rate / 100), 2), dtype=np.float32))
        if stream.route_changed(follow_default=follow):
            raise OSError("Core Audio route changed during tap repair.")
        return stream
    except BaseException:
        stream.close()
        raise


class CoreAudioCapture:
    """Keep both channels on one microphone clock through HAL and optional streaming SRC."""

    def __init__(
        self,
        sample_rate: int,
        channels: int,
        frame_samples: int,
        *,
        audio_device_mode: str = "system_default",
        microphone_id: str | None = None,
        microphone_name: str | None = None,
        speaker_loopback_id: str | None = None,
        speaker_loopback_name: str | None = None,
        microphone_only: bool = False,
        on_route_changed: Callable[[], None] | None = None,
        assistant_echo_detected: Callable[[], bool] | None = None,
    ) -> None:
        if channels != 1 or sample_rate <= 0 or frame_samples * 100 != sample_rate:
            raise ValueError("Core Audio capture requires 10ms mono frames.")
        self._rate = sample_rate
        self._frames = frame_samples
        self._follow = audio_device_mode == "system_default"
        self._mic = (microphone_id, microphone_name)
        self._speaker = (speaker_loopback_id, speaker_loopback_name)
        self._microphone_only = microphone_only
        self._on_route_changed = on_route_changed
        self._assistant_echo = assistant_echo_detected
        self._tap_monitor: TapMonitor | None = None
        self._worker: ThreadPoolExecutor | None = None
        self._replacement: Future[_HALStream] | None = None
        self._stream: _HALStream | None = None
        self._reads = 0
        self._can_recover = True
        self._first: np.ndarray | None = None
        self.microphone_diagnostics: dict[str, object] = {}

    def __enter__(self) -> Self:
        self._open_route()
        return self

    def _replace_route(self) -> None:
        self._close()
        self._open_route()
        if self._on_route_changed:
            self._on_route_changed()

    def _open_route(self) -> None:
        snapshot = device_snapshot()
        if self._follow:
            microphones = sorted(snapshot.microphones, key=lambda d: not d.is_default)
            speaker = snapshot.default_speaker()
        else:
            mic = _selected(snapshot.microphones, *self._mic)
            microphones = [mic] if mic else []
            speaker = _selected(snapshot.speakers, *self._speaker) or snapshot.default_speaker()
        if not microphones:
            raise RuntimeError("Selected microphone device is not available.")

        # If the tap fails, retry the same mic alone before trying another device. System audio permission is optional.
        # Manual selection and microphone permission denial must never open another mic.
        references = [speaker, None] if speaker and not self._microphone_only and host_supports_taps() else [None]
        error = None
        for mic in microphones:
            for reference in references:
                try:
                    self._start(mic, reference)
                except PermissionError:
                    raise
                except OSError as exc:
                    error = exc
                    continue
                if error is not None:
                    _emit_device_diagnostic({
                        "event": "aec-sidecar-device-fallback",
                        "stage": "core_audio_open",
                        "error_type": type(error).__name__,
                        "has_system_reference": reference is not None,
                    })
                return
        raise OSError("Core Audio could not open the selected microphone.") from error

    def _start(self, mic: CoreAudioDevice, speaker: CoreAudioDevice | None) -> None:
        self._stream = _open_stream(mic.id, speaker.id if speaker else None)
        try:
            rate = self._stream.sample_rate
            self._native_frames = round(rate / 100)
            self._resampler = None if rate == self._rate else soxr.ResampleStream(rate, self._rate, 2)
            self._pending = np.empty((0, 2), dtype=np.float32)
            self._has_tap = speaker is not None
            self._tap_monitor = TapMonitor(self._rate) if speaker else None
            self._tap_swaps = 0
            if speaker:
                self._tap_route = (mic.id, speaker.id)
            self._reads = 0
            # A successful open alone is insufficient: verify that the HAL is actually delivering data.
            self._first = self._read()
            self.device_info = DeviceInfo(mic.name, speaker.name if speaker else "")
            self.microphone_diagnostics = {"sample_rate": rate, "has_system_reference": self._has_tap}
        except BaseException:
            self._close()
            raise

    def _close(self) -> None:
        if self._worker is not None:
            # Never let an old replacement outlive a route change or shutdown.
            pending, self._replacement = self._replacement, None
            if pending:
                pending.cancel()
            # Queued close operations must still run after a successful swap.
            self._worker.shutdown(wait=True)
            self._worker = None
            if pending and not pending.cancelled() and pending.exception() is None:
                pending.result().close()
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        self._first = None

    def _check_tap(self, reference: np.ndarray) -> None:
        assert self._stream is not None
        if self._tap_monitor is None or self._replacement is not None:
            return
        reason = self._tap_monitor.observe(
            reference, self._assistant_echo() if self._assistant_echo else False,
        )
        if reason is None:
            return
        if self._worker is None:
            self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="core-audio-tap")
        self._replacement = self._worker.submit(
            _prepare_replacement, *self._tap_route, self._stream, self._follow,
        )
        self.microphone_diagnostics["tap_recovery_reason"] = reason

    def _adopt_replacement(self) -> None:
        pending = self._replacement
        if pending is None or not pending.done():
            return
        self._replacement = None
        assert self._worker is not None and self._stream is not None
        status = "replaced"
        try:
            fresh = pending.result()
        except OSError as exc:
            status = type(exc).__name__
            if isinstance(exc, PermissionError):
                self._tap_monitor = None
        else:
            if self._stream.route_changed(follow_default=self._follow):
                self._worker.submit(fresh.close)
                self._replace_route()
                return
            old, self._stream = self._stream, fresh
            self._worker.submit(old.close)
            # Keep the APM and the evidence of an audible tap on this route.
            # The new handle might still return silent reference buffers.
            self._tap_swaps += 1
            self.microphone_diagnostics["tap_recoveries"] = self._tap_swaps
        _emit_device_diagnostic({
            "event": "aec-sidecar-tap-recovery",
            "reason": self.microphone_diagnostics["tap_recovery_reason"],
            "status": status,
        })

    def __exit__(self, *_args: object) -> None:
        self._close()

    def _read(self) -> np.ndarray:
        assert self._stream is not None
        if self._resampler is None:
            pair = np.empty((self._frames, 2), dtype=np.float32)
            self._stream.read_into(pair)
            return pair
        while len(self._pending) < self._frames:
            block = np.empty((self._native_frames, 2), dtype=np.float32)
            self._stream.read_into(block)
            converted = self._resampler.resample_chunk(block)
            if len(converted):
                self._pending = np.concatenate((self._pending, converted)) if len(self._pending) else converted
        pair, self._pending = self._pending[:self._frames], self._pending[self._frames:]
        return pair

    def read_frame_pair(self) -> tuple[np.ndarray, np.ndarray]:
        if self._stream is None:
            raise RuntimeError("Core Audio input is closed.")
        self._adopt_replacement()
        # Re-evaluate the route once per second, not in the real-time callback.
        if self._reads >= 100:
            self._reads = 0
            self._can_recover = True
            if self._stream.route_changed(follow_default=self._follow):
                self._replace_route()
        if self._first is None:
            try:
                self._first = self._read()
            except PermissionError:
                raise
            except OSError:
                # A USB device can vanish in the middle of a read. Reopen in place once,
                # keeping the LiveKit track. Let the supervisor back off on repeated failure.
                if self._microphone_only or not self._can_recover:
                    raise
                self._can_recover = False
                self._replace_route()
        pair, self._first = self._first, None
        assert pair is not None
        self._reads += 1
        if self._has_tap:
            self._check_tap(pair[:, 0])
        reference = pair[:, :1] if self._has_tap else np.zeros((self._frames, 1), dtype=np.float32)
        return reference, pair[:, 1:]


class SpeechDecimator:
    """Continuous 48 → 16 kHz voice conversion with a fixed 2 ms group delay.

    Keep the previous 192 samples across APM calls. A Kaiser-windowed low-pass
    preserves the speech band through 6.7 kHz and rejects aliasing above 8 kHz.
    This avoids invoking a new sample-rate converter for every 10 ms packet.
    """

    def __init__(self) -> None:
        offsets = np.arange(-96, 97)
        cutoff = 7350 / 48000
        kernel = np.sinc(2 * cutoff * offsets) * np.kaiser(len(offsets), 7.857)
        self._kernel = (kernel / kernel.sum()).astype(np.float32)
        self._samples = np.zeros(192 + 480, dtype=np.float32)

    def process(self, pcm16: bytes) -> bytes:
        self._samples[192:] = np.frombuffer(pcm16, dtype="<i2")
        filtered = np.convolve(self._samples, self._kernel, "valid")[::3]
        self._samples[:192] = self._samples[-192:]
        return np.clip(np.rint(filtered), -32768, 32767).astype("<i2").tobytes()
