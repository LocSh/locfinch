"""Per-session call recording (Phase 5).

Honest design: TWO separate mono 16 kHz WAV tracks (mic.wav, assistant.wav),
not one mixed file. The uplink and downlink share no sample-accurate common
clock on the server, so a "mixed" file would fake an alignment we don't have;
two tracks keep the truth and can be aligned later by ear or by tooling.

- mic.wav records the exact 16 kHz mono s16 PCM that VAD/STT consume (via a
  PcmSink subscriber; drop-oldest like every other consumer, counted).
- assistant.wav records what AssistantAudioTrack ACTUALLY sent, silence
  frames included — so the file matches what the browser could have heard.

Files live under <data_dir>/recordings/<session_id>/ and survive session
close (finalized on close/stop). Since ADR-059 a shipped retention policy
owns what stays on disk — core/retention.py keeps the newest LF_RECORDING_MAX_SESSIONS
sessions' audio and sweeps older finished sessions. That module says what is and is not
swept; this one only ever writes.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from wave import Wave_write, open as wave_open

log = logging.getLogger("locfinch.recording")

SR = 16_000
VALID_NAMES = ("mic.wav", "assistant.wav")


class SessionRecorder:
    def __init__(self, root: Path, session_id: str) -> None:
        self.dir = root / session_id
        self._mic: Wave_write | None = None
        self._asst: Wave_write | None = None
        self._sink = None
        self._track = None
        self._q: asyncio.Queue[bytes] | None = None
        self._task: asyncio.Task | None = None
        self.mic_bytes = 0
        self.assistant_bytes = 0
        self.closed = False

    @staticmethod
    def _open(path: Path) -> Wave_write:
        w = wave_open(str(path), "wb")
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        return w

    async def start(self, sink, out_track) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._mic = self._open(self.dir / "mic.wav")
        self._asst = self._open(self.dir / "assistant.wav")
        self._sink, self._track = sink, out_track
        self._q = sink.subscribe(max_seconds=10.0)
        out_track.rec_cb = self._on_assistant
        self._task = asyncio.create_task(self._pump())

    def _on_assistant(self, pcm: bytes) -> None:
        if self._asst is not None:
            self._asst.writeframes(pcm)
            self.assistant_bytes += len(pcm)

    async def _pump(self) -> None:
        assert self._q is not None
        try:
            while True:
                chunk = await self._q.get()
                if self._mic is not None:
                    self._mic.writeframes(chunk)
                    self.mic_bytes += len(chunk)
        except asyncio.CancelledError:
            raise
        except OSError:
            log.warning("recording write failed under %s", self.dir, exc_info=True)

    async def stop(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._sink is not None and self._q is not None:
            self._sink.unsubscribe(self._q)
        if self._track is not None:
            self._track.rec_cb = None
        for w in (self._mic, self._asst):
            if w is not None:
                w.close()
        self._mic = self._asst = None

    def files(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.wav")):
            st = p.stat()
            out.append({"name": p.name, "bytes": st.st_size})
        return out
