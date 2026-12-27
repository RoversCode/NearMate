"""Mac echo cancellation with independent system and assistant references."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable

import numpy as np
from audio_aec_poc.livekit_aec import LiveKitAecProcessor

from audio_aec_sidecar.assistant_reference import AssistantReference

_RENDER_POWER = 32**2  # About -60 dBFS, above decoder comfort noise.
_HISTORY_FRAMES = 40
_MIC_FRAMES = 5
_MATCH_HOLD = 25  # 250 ms of double talk or reverberation.
_MIN_MATCH = 0.45**2
_STRONG_MATCH = 0.7**2  # All scores are squared normalized correlations.
_SWITCH_RATIO = 4  # 6 dB of residual echo reduction in either direction.


def _power(pcm16: bytes) -> float:
    samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32)
    return float(samples @ samples) / len(samples)


def _features(pcm: np.ndarray, step: int) -> np.ndarray:
    # Average to about 8 kHz, then difference to reduce false matches from
    # similar voice pitch or DC offsets. Align the end of both windows.
    blocks = pcm[len(pcm) % step:].reshape(-1, step)
    return np.diff(blocks.mean(axis=1, dtype=np.float32))


class _DownlinkAlignment:
    """Track the relative delay of the avatar and sidecar LiveKit subscribers.

    Compare 50 ms of microphone input with the last 400 ms of downlink audio.
    Only the reference is delayed. No microphone samples are held back or lost.
    """

    def __init__(self) -> None:
        self._render: deque[bytes] = deque(maxlen=_HISTORY_FRAMES)
        self._mic: deque[bytes] = deque(maxlen=_MIC_FRAMES)
        self._offset = 0
        self._candidate: int | None = None
        self._active = 0
        self._check = False
        self._match_frames = 0
        self._tracking_frames = 0
        self.coherence = 0.0

    @property
    def matched(self) -> bool:
        return self._match_frames > 0

    def align(self, reference: bytes, microphone: bytes) -> bytes:
        self._match_frames = max(0, self._match_frames - 1)
        self._render.append(reference)
        self._mic.append(microphone)
        if _power(reference) > _RENDER_POWER:
            self._active = _HISTORY_FRAMES
        elif self._active:
            self._active -= 1
        if not self._active:
            self._match_frames = 0
            self._tracking_frames = 0
            self.coherence = 0.0
            self._candidate = None
            return reference

        # A jitter buffer can stretch a word by several milliseconds. Track
        # each packet once locked. Otherwise check steady delays every 20 ms.
        self._tracking_frames = max(0, self._tracking_frames - 1)
        self._check = bool(self._tracking_frames) or not self.matched or not self._check
        samples = len(reference) // 2
        if self._check and len(self._mic) == _MIC_FRAMES:
            self._update_delay(samples)
        frames, remainder = divmod(self._offset, samples)
        current = self._render[-1 - frames]
        if not remainder:
            return current
        return self._render[-2 - frames][-2 * remainder:] + current[:-2 * remainder]

    def _update_delay(self, samples: int) -> None:
        self.coherence = 0.0
        step = max(1, samples // 80)
        mic = _features(np.frombuffer(b"".join(self._mic), dtype="<i2"), step)
        if self._tracking_frames:
            mic = mic[-(samples // step - 1):]
        energy = float(mic @ mic)
        if energy < len(mic) * 10**2:
            self._candidate = None
            return
        # Normalized cross-correlation for every possible playback delay.
        pcm = np.frombuffer(b"".join(self._render), dtype="<i2")
        render = _features(pcm, step)
        correlation = np.correlate(render, mic, "valid")
        sums = np.cumsum(np.square(render), dtype=np.float64)
        power = sums[len(mic) - 1:].copy()
        power[1:] -= sums[:-len(mic)]
        score = correlation**2 / (energy * (power + len(mic) * _RENDER_POWER))
        if self._tracking_frames:
            # A short vowel may match at many lags. Prefer the last measured
            # delay but still let a strong new peak move outside this frame.
            lags = np.arange(len(score) - 1, -1, -1) * step
            distance = np.abs(lags - self._offset - samples)
            peak = int(np.argmax(score / (1 + 0.7 * np.minimum(1, distance / samples))))
        else:
            peak = int(np.argmax(score))
        lag = (len(score) - 1 - peak) * step
        self.coherence = float(score[peak])
        # A broadband echo halfway between two 8 kHz samples splits its
        # correlation peak. Check just the two half-steps around a weak peak.
        if step > 1 and 0.26**2 <= self.coherence < _STRONG_MATCH:
            for offset in (lag - step // 2, lag + step // 2):
                end = len(pcm) - offset
                start = end - (len(mic) + 1) * step
                if start < 0 or offset < 0:
                    continue
                part = _features(pcm[start:end], step)
                power_at_offset = float(part @ part) + len(mic) * _RENDER_POWER
                refined = float(part @ mic) ** 2 / (energy * power_at_offset)
                if refined > max(self.coherence, 0.85**2):
                    self.coherence = refined
                    lag = offset
        if self.coherence >= (_STRONG_MATCH if self._tracking_frames else 0.95**2):
            self._tracking_frames = _MATCH_HOLD
        # Accept a strong match or two consistent estimates. Allow 5 ms of
        # uncertainty at onset and smaller corrections once aligned.
        tolerance = samples // 2
        if self.matched:
            tolerance = samples // 5 if self._tracking_frames else samples // 10
        consistent = self._candidate is not None and abs(lag - self._candidate) <= tolerance
        self._candidate = lag if self.coherence >= _MIN_MATCH else None
        if self._candidate is None or (not consistent and self.coherence < 0.85**2):
            return
        # Expire a tentative match after 50 ms.
        self._match_frames = _MATCH_HOLD if self.matched or self.coherence >= _STRONG_MATCH else 5
        # Leave 10 ms for APM to track fine changes in the acoustic path.
        offset = max(0, lag - samples)
        if abs(offset - self._offset) > (samples // 10 if self._tracking_frames else samples // 2):
            self._offset = offset


class MacEchoCanceller:
    """Compare two independent APM outputs without mixing different render clocks."""

    def __init__(self, reference: AssistantReference, factory: Callable[[], LiveKitAecProcessor]) -> None:
        self._reference = reference
        self._factory = factory
        self.reset()

    def reset(self) -> None:
        self._reference.reset()
        self._system = self._factory()
        self._assistant = self._factory()
        self._alignment = _DownlinkAlignment()
        self._system_power = self._assistant_power = 0.0
        self._use_assistant = False
        self.selected_reference = b""

    def assistant_echo_detected(self) -> bool:
        """A fresh match in the microphone, not just an active downlink."""
        return self._alignment.matched and self._alignment.coherence >= _MIN_MATCH

    def process_frame(self, system: bytes, microphone: bytes) -> bytes:
        assistant = self._alignment.align(self._reference.read_frame(), microphone)
        # Each APM learns its own delay. Switching the input to one APM mid-call
        # would leak the first syllables while it re-learns the acoustic path.
        system_clean = self._system.process_frame(system, microphone)
        assistant_clean = self._assistant.process_frame(assistant, microphone)

        # Compare ~20 ms of residual power with a noise floor. During double
        # talk both outputs contain the same local voice: stay on the current
        # path unless one has a clear advantage.
        system_power = _power(system_clean)
        assistant_power = _power(assistant_clean)
        self._system_power = 0.55 * self._system_power + 0.45 * (system_power + 16**2)
        self._assistant_power = 0.55 * self._assistant_power + 0.45 * (assistant_power + 16**2)
        if not self._alignment.matched or self._assistant_power > _SWITCH_RATIO * self._system_power:
            self._use_assistant = False
        elif self._system_power > _SWITCH_RATIO * self._assistant_power:
            self._use_assistant = True

        if self._use_assistant:
            self.selected_reference = assistant
            # During a timing correction, APM may still leak a coherent echo.
            # Attenuate only the matched residual, leaving the noise floor
            # intact. A local speaker breaks coherence and releases this gain.
            if self._alignment.coherence >= _STRONG_MATCH and assistant_power > 8**2:
                gain = max(0.05, 1 - self._alignment.coherence, 8 / np.sqrt(assistant_power))
                return (np.frombuffer(assistant_clean, "<i2") * gain).astype("<i2").tobytes()
            return assistant_clean
        self.selected_reference = system
        return system_clean
