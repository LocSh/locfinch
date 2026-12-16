"""Assistant audio downlink (Phase 4): PcmOutBuffer -> AssistantAudioTrack.

Canonical assistant audio is 16 kHz mono s16le (what TTS engines emit). The
WebRTC track converts each 20 ms frame to 48 kHz stereo via linear
interpolation (1:3) and feeds aiortc's Opus encoder packed s16 — the same
frame discipline proven against a loopback WebRTC client in development (one interleaved plane,
3840 bytes per stereo 960-sample frame).

When the buffer is empty the track emits silence (it must keep producing
frames for pacing) — silence, not fake speech: nothing is played unless a TTS
engine actually wrote PCM. When it is fuller than its high-water mark the
producer waits instead of writing (ADR-066), so a fast voice cannot fill the
queue and have audio thrown away before it was ever played.
"""
from __future__ import annotations

import asyncio
import struct
from collections import deque

from av import AudioFrame
from aiortc import MediaStreamTrack

SAMPLES_PER_FRAME = 960       # 20 ms at 48 kHz
SR_OUT = 48000
SR_IN = 16000
IN_SAMPLES_PER_FRAME = SAMPLES_PER_FRAME // 3  # 320 samples = 20 ms at 16 kHz
BYTES_PER_IN_FRAME = IN_SAMPLES_PER_FRAME * 2


BYTES_PER_SEC = SR_IN * 2


class PcmOutBuffer:
    """Byte-budgeted FIFO of 16 kHz mono s16 PCM: the producer WAITS, it does not discard.

    Two limits, deliberately different (ADR-066):

    * ``high_water_bytes`` — the normal flow control. A synthesis producer that
      is faster than real time (Goldfinch renders roughly 33x faster on CPU
      alone) waits here until the track has taken some audio. Nothing is lost;
      the rest of the reply is simply synthesized a moment later.
    * ``max_bytes`` — a last-resort ceiling so a track that stopped draining
      cannot grow the queue without bound. Overflow counts ``dropped_bytes``,
      and /webrtc/stats/{id} reports it; with the wait in place it stays 0.

    The old buffer had only the ceiling (15 s), so a long reply outran it and
    the OLDEST UNPLAYED audio was discarded — what the listener hears as the
    reply starting and then jumping ahead into the middle of a sentence.

    ``clear()`` (barge-in) counts ``flushed_bytes``, not ``dropped_bytes``:
    throwing away audio because the listener interrupted is not the same as
    losing audio, and the stats surface must not blur the two.
    """

    def __init__(self, max_seconds: float = 45.0, high_water_seconds: float = 5.0) -> None:
        self._max_bytes = int(max_seconds * BYTES_PER_SEC)
        # never below one played frame, or the wait would never let anything in
        self._high_bytes = max(BYTES_PER_IN_FRAME, int(high_water_seconds * BYTES_PER_SEC))
        self._q: deque[bytes] = deque()
        self._bytes = 0
        self.dropped_bytes = 0
        self.flushed_bytes = 0
        self._room = asyncio.Event()
        self._room.set()

    def has_room(self) -> bool:
        """True while the buffer sits below the high-water mark (producer may write)."""
        return self._bytes < self._high_bytes

    async def wait_room(self, timeout: float = 0.2) -> bool:
        """Sleep until the track has taken enough audio, or until clear() wakes us.

        True = there is room to write. False = the poll beat elapsed with the queue
        still full, so the caller must re-check its own state (is this reply still
        alive?) before writing again. The wait is bounded on purpose: a producer
        parked here forever would also never notice that its reply was interrupted.
        """
        deadline = asyncio.get_running_loop().time() + timeout
        while not self.has_room():
            self._room.clear()
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                self._room.set()  # leave the event usable for whoever waits next
                return False
            try:
                await asyncio.wait_for(self._room.wait(), left)
            except asyncio.TimeoutError:
                self._room.set()
                return False
        self._room.set()
        return True

    def _room_maybe_set(self) -> None:
        if self.has_room():
            self._room.set()

    def put(self, pcm: bytes) -> None:
        self._q.append(pcm)
        self._bytes += len(pcm)
        while self._bytes > self._max_bytes and self._q:
            dropped = self._q.popleft()
            self._bytes -= len(dropped)
            self.dropped_bytes += len(dropped)
        self._room_maybe_set()

    def clear(self) -> None:
        """Flush (interruption): drop everything pending."""
        self.flushed_bytes += self._bytes
        self._q.clear()
        self._bytes = 0
        self._room.set()  # wake a producer waiting to write; it re-checks its generation

    def take(self, n_bytes: int) -> bytes:
        """Take up to n_bytes; zero-pads at the end so callers always get n_bytes."""
        out = bytearray()
        while len(out) < n_bytes and self._q:
            chunk = self._q.popleft()
            if len(chunk) > n_bytes - len(out):
                self._q.appendleft(chunk[n_bytes - len(out):])
                chunk = chunk[: n_bytes - len(out)]
            out += chunk
            self._bytes -= len(chunk)
        if len(out) < n_bytes:
            out += b"\0" * (n_bytes - len(out))
        self._room_maybe_set()
        return bytes(out)

    @property
    def buffered_bytes(self) -> int:
        return self._bytes

    @property
    def buffered_seconds(self) -> float:
        return self._bytes / BYTES_PER_SEC

    @property
    def dropped_seconds(self) -> float:
        """Audio the hard ceiling threw away. 0.0 means nothing was lost."""
        return self.dropped_bytes / BYTES_PER_SEC

    @property
    def flushed_seconds(self) -> float:
        """Audio the listener interrupted away (barge-in), by their own doing."""
        return self.flushed_bytes / BYTES_PER_SEC


class AssistantAudioTrack(MediaStreamTrack):
    """Sendonly track: drains a PcmOutBuffer into paced 48 kHz stereo frames."""

    kind = "audio"

    def __init__(self, buf: PcmOutBuffer) -> None:
        super().__init__()
        self._buf = buf
        self._pts = 0
        self._t0: float | None = None
        self.frames_out = 0
        self.silent_frames = 0
        # Optional tap for call recording: called with the exact 640-byte
        # 16 kHz mono frame (including padded silence) before it is upsampled.
        self.rec_cb = None

    def _next_samples(self) -> list[int]:
        raw = self._buf.take(BYTES_PER_IN_FRAME)
        if self.rec_cb is not None:
            self.rec_cb(raw)
        in_s = memoryview(raw).cast("h")
        if all(b == 0 for b in raw):
            self.silent_frames += 1
        # linear interpolation 16k -> 48k (1:3)
        out: list[int] = []
        prev = in_s[0] if len(in_s) else 0
        for i in range(len(in_s)):
            cur = in_s[i]
            out.append(prev + (cur - prev) // 4)
            out.append(prev + (cur - prev) // 2)
            out.append(prev + 3 * (cur - prev) // 4)
            prev = cur
        while len(out) < SAMPLES_PER_FRAME:
            out.append(0)
        return out[:SAMPLES_PER_FRAME]

    async def recv(self) -> AudioFrame:
        loop = asyncio.get_event_loop()
        if self._t0 is None:
            self._t0 = loop.time()
        frame = AudioFrame(format="s16", layout="stereo", samples=SAMPLES_PER_FRAME)
        frame.sample_rate = SR_OUT
        frame.pts = self._pts
        self._pts += SAMPLES_PER_FRAME
        self.frames_out += 1
        mono = self._next_samples()
        interleaved: list[int] = []
        for s in mono:
            interleaved.append(s)
            interleaved.append(s)
        frame.planes[0].update(struct.pack(f"<{len(interleaved)}h", *interleaved))
        await asyncio.sleep(max(0.0, self._pts / SR_OUT - (loop.time() - self._t0)))
        return frame
