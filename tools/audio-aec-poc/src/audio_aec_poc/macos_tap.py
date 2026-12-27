"""Detect damaged Core Audio tap data on the consumer side of the HAL ring."""

from __future__ import annotations

from collections import deque

import numpy as np

_RETRY_FRAMES = 500  # Five seconds at 10 ms per frame.
_MAX_RETRY_FRAMES = 6000


class TapMonitor:
    """Inspect 10 ms blocks without retaining audio or assuming silence is an error."""

    def __init__(self, rate: int) -> None:
        self._rate = rate
        self._activity: deque[np.ndarray] = deque(maxlen=20)
        self._echo: deque[bool] = deque(maxlen=25)
        self._active_frames = 0
        self._silent_frames = 0
        self._check = 0
        self._cooldown = 0
        self._retry_delay = _RETRY_FRAMES
        self._stable_frames = 0

    def observe(self, reference: np.ndarray, echo_detected: bool) -> str | None:
        """Return a repair reason, backing off if new handles also fail."""
        reason = self._classify(reference, echo_detected)
        if self._cooldown:
            self._cooldown -= 1
            return None
        if reason is None:
            self._stable_frames += 1
            if self._stable_frames >= _RETRY_FRAMES:
                self._retry_delay = _RETRY_FRAMES
            return None
        self._stable_frames = 0
        self._cooldown = self._retry_delay
        self._retry_delay = min(_MAX_RETRY_FRAMES, 2 * self._retry_delay)
        return reason

    def _classify(self, reference: np.ndarray, echo_detected: bool) -> str | None:
        magnitude = np.abs(reference)
        self._activity.append(magnitude > 1e-7)
        if magnitude.max() < 1.0 / 32767:  # Silent after float32_to_pcm16.
            # An unavailable or unapproved tap can be silent from startup.
            # Only count silence against a previously working tap if the mic
            # still contains the assistant's actual waveform.
            self._silent_frames += 1
            self._echo.append(echo_detected)
            # The last healthy tap frame can still produce a delayed echo.
            # Wait out the full 400 ms reference history and require a new
            # match now, even if earlier frames had high correlation.
            if self._active_frames >= 10 and self._silent_frames >= 40 and echo_detected and sum(self._echo) >= 8:
                return "missing_playback"
            return None

        self._echo.clear()
        self._silent_frames = 0
        self._active_frames += 1
        self._check = (self._check + 1) % 3
        if not self._check and self._periodic_gaps():
            return "periodic_gaps"
        return None

    def _periodic_gaps(self) -> bool:
        # After an output deadline miss, HAL may zero-fill the same portion
        # of every device buffer. The 10 ms consumer frame is not aligned to
        # those buffers. Measure the spacing of holes across frame boundaries.
        live = np.flatnonzero(np.concatenate(self._activity))
        gaps = np.diff(live) - 1
        holes = np.flatnonzero(gaps >= self._rate * 0.0005)
        if len(holes) < 8:
            return False
        holes = holes[-8:]
        widths = gaps[holes]
        intervals = np.diff(live[holes] + widths * 0.5)
        period = np.median(intervals)
        # Require repeated, similarly sized holes. Short silences between
        # words, individual missing packets and zero crossings don't qualify.
        return bool(
            self._rate * 0.002 <= period <= self._rate * 0.024
            and np.max(np.abs(intervals - period)) < period * 0.15
            and np.ptp(widths) < period * 0.25
        )
