"""A bounded, local copy of the assistant downlink for macOS echo cancellation."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from contextlib import aclosing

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

    def read_frame(self) -> bytes:
        # A working tap can stop or drift without a route change. Keep decoding
        # the downlink so its echo filter has already converged if that happens.
        if not self._listening:
            self._listening = True
            self._room.on("track_subscribed", self._subscribe)
            self._room.on("track_unsubscribed", self._unsubscribe)
            for participant in self._room.remote_participants.values():
                for publication in participant.track_publications.values():
                    if publication.track is not None:
                        self._subscribe(publication.track, publication, participant)
        return self._frames.popleft() if self._frames else self._silence

    def _subscribe(self, track, publication, _participant) -> None:
        if publication.name != "assistant-audio" or track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        if track is self._track and self._reader and not self._reader.done():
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
        # A local decoder can end while the room publication remains live. A
        # new subscription event is not guaranteed. Retry off the capture path.
        retry_seconds = 0.5
        while self._track is track:
            try:
                stream = rtc.AudioStream(
                    track, sample_rate=self._sample_rate, num_channels=1, frame_size_ms=10, capacity=3
                )
                async with aclosing(stream):
                    async for event in stream:
                        if self._track is not track:
                            return
                        frame = bytes(event.frame.data)
                        if len(frame) == len(self._silence):
                            self._frames.append(frame)
                            retry_seconds = 0.5
            except Exception:  # noqa: BLE001 - A failed optional SDK stream must not stop the mic.
                if retry_seconds == 0.5:
                    logging.getLogger(__name__).warning("Assistant echo reference unavailable, retrying.")
            if self._track is track:
                self._frames.clear()
                await asyncio.sleep(retry_seconds)
                retry_seconds = min(8.0, retry_seconds * 2)

    def reset(self) -> None:
        """Discard queued audio from the previous output route."""
        self._frames.clear()

    async def aclose(self) -> None:
        if self._listening:
            self._room.off("track_subscribed", self._subscribe)
            self._room.off("track_unsubscribed", self._unsubscribe)
            self._listening = False
        self._unsubscribe(self._track, None, None)
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
