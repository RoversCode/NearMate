"""Local APM reference when a Mac cannot supply system audio.

A denied Core Audio tap can produce zeroes without an error. Reuse the room's
assistant-audio subscription until the tap actually delivers a signal. Nothing
from this path is sent to the output device or published as a separate track.
"""

from __future__ import annotations

import asyncio
from collections import deque
import logging

from livekit import rtc


class AssistantReference:
    def __init__(self, room: rtc.Room, *, sample_rate: int) -> None:
        self._room = room
        self._sample_rate = sample_rate
        self._silence = bytes(sample_rate // 100 * 2)
        self._frames: deque[bytes] = deque(maxlen=3)
        self._tasks: set[asyncio.Task] = set()
        self._reader: asyncio.Task | None = None
        self._track: rtc.RemoteAudioTrack | None = None
        self._listening = False
        self._tap_active = False

    def select(self, system_pcm16: bytes) -> bytes:
        if self._tap_active:
            return system_pcm16
        if system_pcm16 != self._silence:
            # Stop decoding a second copy as soon as the native tap supplies real output.
            self._tap_active = True
            self._stop()
            self._room.on("track_published", self._suspend)
            for participant in self._room.remote_participants.values():
                for publication in participant.track_publications.values():
                    self._suspend(publication, participant)
            return system_pcm16
        if not self._listening:
            self._listening = True
            self._room.on("track_subscribed", self._subscribe)
            self._room.on("track_unsubscribed", self._unsubscribe)
            for participant in self._room.remote_participants.values():
                for publication in participant.track_publications.values():
                    if publication.track is not None:
                        self._subscribe(publication.track, publication, participant)
        return self._frames.popleft() if self._frames else system_pcm16

    def _suspend(self, publication, _participant) -> None:
        # This only changes the sidecar's subscription. The avatar still plays the original track.
        if publication.name == "assistant-audio":
            publication.set_subscribed(False)

    def _subscribe(self, track, publication, _participant) -> None:
        if publication.name != "assistant-audio" or track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        self._unsubscribe(self._track, None, None)
        self._track = track
        self._reader = asyncio.create_task(self._consume(track))
        self._tasks.add(self._reader)
        self._reader.add_done_callback(self._tasks.discard)

    def _unsubscribe(self, track, _publication, _participant) -> None:
        if track is not self._track:
            return
        if self._reader:
            self._reader.cancel()
            self._reader = None
        self._track = None
        self._frames.clear()

    async def _consume(self, track) -> None:
        try:
            stream = rtc.AudioStream(
                track, sample_rate=self._sample_rate, num_channels=1, frame_size_ms=10, capacity=3
            )
            try:
                async for event in stream:
                    if self._track is not track:
                        break
                    frame = bytes(event.frame.data)
                    if len(frame) == len(self._silence):
                        self._frames.append(frame)
            finally:
                await stream.aclose()
        except Exception:
            # A reference failure must not take down an otherwise working microphone.
            logging.getLogger(__name__).warning("Assistant echo reference unavailable.")

    def _stop(self) -> None:
        if self._listening:
            self._room.off("track_subscribed", self._subscribe)
            self._room.off("track_unsubscribed", self._unsubscribe)
            self._listening = False
        self._unsubscribe(self._track, None, None)

    def reset(self) -> None:
        """A new output route may have a different tap and latency."""
        self._stop()
        if self._tap_active:
            self._room.off("track_published", self._suspend)
            self._tap_active = False
            for participant in self._room.remote_participants.values():
                for publication in participant.track_publications.values():
                    if publication.name == "assistant-audio":
                        publication.set_subscribed(True)

    async def aclose(self) -> None:
        if self._tap_active:
            self._room.off("track_published", self._suspend)
        self._stop()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
