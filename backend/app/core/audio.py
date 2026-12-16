"""Audio plumbing v0 (Phase 3 spike): WebRTC AudioFrame -> canonical session PCM.

Canonical internal input format: signed 16-bit little-endian PCM, 16 kHz, mono —
what VAD and STT consume. WebRTC delivers 48 kHz (often stereo) planar s16; we
convert with PyAV's resampler (same library that decodes the RTP payload).
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque

import av
from aiortc import MediaStreamTrack
from av import AudioFrame

log = logging.getLogger("locfinch.audio")

TARGET_RATE = 16_000
TARGET_LAYOUT = "mono"


class PcmSink:
    """Consumes converted 16 kHz mono s16 PCM chunks; keeps a bounded tail.

    A deque with a byte budget (default 60 s) is simpler and more honest than
    an item-count queue when chunk sizes vary: consumers see the most recent
    audio, never a mid-stream hole beyond the budget.
    """

    def __init__(self, max_seconds: float = 60.0) -> None:
        budget = int(16_000 * 2 * max_seconds)
        self._chunks: deque[bytes] = deque()
        self._budget = budget
        self._kept = 0
        self.total_bytes = 0
        self._subs: list[asyncio.Queue[bytes]] = []

    def push(self, pcm: bytes) -> None:
        self.total_bytes += len(pcm)
        self._chunks.append(pcm)
        self._kept += len(pcm)
        while self._kept > self._budget and self._chunks:
            self._kept -= len(self._chunks.popleft())
        for q in self._subs:  # live fan-out (VAD etc.); drop-oldest per subscriber
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(pcm)

    def subscribe(self, max_seconds: float = 5.0) -> asyncio.Queue[bytes]:
        """Live chunk stream; slow consumers drop oldest (never block the pump)."""
        q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=max(4, int(max_seconds * 16_000 * 2) // 640))
        self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[bytes]) -> None:
        if q in self._subs:
            self._subs.remove(q)

    def snapshot(self) -> bytes:
        return b"".join(self._chunks)

    def reset(self) -> None:
        self._chunks.clear()
        self._kept = 0


class AudioInputPipeline:
    """aiortc audio track -> 16 kHz mono s16 chunks delivered to a PcmSink."""

    def __init__(self, track: MediaStreamTrack, sink: PcmSink) -> None:
        self._track = track
        self._sink = sink
        self._resampler = av.AudioResampler(format="s16", layout=TARGET_LAYOUT, rate=TARGET_RATE)
        self._task: asyncio.Task | None = None
        self.frames_in = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._pump())

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _pump(self) -> None:
        try:
            while True:
                frame = await self._track.recv()
                if not isinstance(frame, AudioFrame):
                    continue
                self.frames_in += 1
                if self.frames_in == 1:
                    log.info("first audio frame: rate=%s layout=%s format=%s samples=%s",
                             frame.sample_rate, frame.layout.name, frame.format.name, frame.samples)
                for out in self._resampler.resample(frame):
                    # s16 planar, single channel after mono layout
                    self._sink.push(bytes(out.planes[0]))
        except Exception as exc:  # track ended/errored: end pipeline cleanly
            log.warning("audio pipeline ended: %r", exc)
