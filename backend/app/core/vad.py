"""Voice activity detection (Phase 3): Silero VAD (ONNX) over the 16 kHz PCM stream.

Segments the canonical session audio (s16le, 16 kHz mono from PcmSink) into
speech start/end events used for turn detection and barge-in. Runs on CPU via
onnxruntime: one 512-sample window (~32 ms of audio) per inference, so it stays
far inside real-time on this machine.

Honesty note: these are VAD probabilities, not transcripts — a speech_start
event means "audio that looks like speech began", nothing more.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import numpy as np
import onnxruntime as ort

log = logging.getLogger("locfinch.vad")

MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "silero_vad.onnx"
WINDOW = 512  # samples per inference at 16 kHz (32 ms)
CONTEXT = 64  # samples of previous audio prepended by the v6 model
SR = 16_000

# Runtime-tunable defaults (editable via PUT /api/v1/system/vad; applied to new
# sessions/WebRTC offers, not to VAD tasks already running).
VAD_DEFAULTS: dict = {
    "start_threshold": 0.5,
    "end_threshold": 0.35,
    "min_silence_ms": 500,
    "max_speech_s": 30.0,
    "pad_ms": 100,
}

# (min, max) per knob — shared by PUT /system/vad validation and per-profile
# overrides (core.profiles.VadConfig keeps matching Field bounds).
VAD_LIMITS: dict[str, tuple[float, float]] = {
    "start_threshold": (0.05, 0.95),
    "end_threshold": (0.05, 0.95),
    "min_silence_ms": (100, 3000),
    "max_speech_s": (5.0, 120.0),
    "pad_ms": (0, 500),
}


def resolve_vad_cfg(base: dict, override: dict | None) -> dict:
    """Effective VAD config for one session: global settings merged with the
    profile's per-session overrides. If the mix breaks hysteresis (end >= start
    — impossible within each source alone, possible across them), the end
    threshold is clamped below start and the clamp is logged, never silent."""
    cfg = dict(base)
    if override:
        cfg.update({k: v for k, v in override.items()
                    if k in VAD_DEFAULTS and v is not None})
    if cfg["end_threshold"] >= cfg["start_threshold"]:
        clamped = round(cfg["start_threshold"] - 0.05, 3)
        log.warning("vad hysteresis broken by override (end %.2f >= start %.2f) "
                    "— clamping end_threshold to %.2f",
                    cfg["end_threshold"], cfg["start_threshold"], clamped)
        cfg["end_threshold"] = clamped
    return cfg


@dataclass(frozen=True)
class VadEvent:
    kind: str  # "speech_start" | "speech_end"
    start_sample: int
    end_sample: int  # == start_sample for speech_start
    prob: float
    audio: bytes = b""  # segment PCM (s16le/16k mono, incl. pad) on speech_end only


class SileroVad:
    """Stateful stream segmenter with hysteresis, ported from Silero's v5
    reference logic (start threshold / lower end threshold + trailing silence)."""

    def __init__(
        self,
        model_path: Path = MODEL_PATH,
        start_threshold: float = 0.5,
        end_threshold: float = 0.35,
        min_silence_ms: int = 500,
        max_speech_s: float = 30.0,
        pad_ms: int = 100,
    ) -> None:
        so = ort.SessionOptions()
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = 1
        self._sess = ort.InferenceSession(str(model_path), so, providers=["CPUExecutionProvider"])
        self._input = self._sess.get_inputs()[0].name
        self._state = self._sess.get_inputs()[1].name
        self._sr_name = self._sess.get_inputs()[2].name
        self._reset_state()

        self.start_threshold = start_threshold
        self.end_threshold = end_threshold
        self.min_silence = int(min_silence_ms * SR / 1000)
        self.max_speech = int(max_speech_s * SR)
        self.pad = int(pad_ms * SR / 1000)
        self._rms = 0.0
        self.events: list[VadEvent] = []  # last-chunk events, drained by push()

    def _reset_state(self) -> None:
        self._st = np.zeros((2, 1, 128), dtype=np.float32)
        self._ctx = np.zeros(CONTEXT, dtype=np.float32)
        self._pending = np.empty(0, dtype=np.int16)
        self._pos = 0  # samples consumed from stream start
        self._in_speech = False
        self._speech_start = 0
        self._silence_run = 0
        self._last_prob = 0.0

    @property
    def speaking(self) -> bool:
        """True between speech_start and speech_end (drives barge-in)."""
        return self._in_speech

    @property
    def speech_start_sample(self) -> int:
        """Start sample of the current/last speech segment; used to verify a
        delayed smart barge-in still belongs to the same utterance."""
        return self._speech_start

    @property
    def rms(self) -> float:
        """Input level 0..1 (exponential), for UI meters — not a speech indicator."""
        return self._rms

    def push(self, pcm: bytes) -> list[VadEvent]:
        """Feed s16le mono bytes of any length; returns events generated now."""
        self._pending = np.concatenate(
            (self._pending, np.frombuffer(pcm, dtype=np.int16))
        )
        out: list[VadEvent] = []
        while self._pending.size >= WINDOW:
            window, self._pending = self._pending[:WINDOW], self._pending[WINDOW:]
            out.extend(self._window(window))
        self.events = out
        return out

    def _window(self, window: np.ndarray) -> list[VadEvent]:
        f = window.astype(np.float32) / 32768.0
        self._rms = max(0.9 * self._rms, float(np.sqrt(np.mean(f * f))) if window.size else 0.0)
        # v6 ONNX wants [last 64 context samples | current 512 window]
        x = np.concatenate((self._ctx, f)).reshape(1, -1)
        prob, self._st = self._sess.run(None, {self._input: x,
                                               self._state: self._st,
                                               self._sr_name: np.array(SR, dtype=np.int64)})
        self._ctx = f[-CONTEXT:]
        self._last_prob = float(prob[0, 0])
        end = self._pos + WINDOW  # exclusive sample end of this window
        ev: list[VadEvent] = []

        if not self._in_speech:
            if self._last_prob >= self.start_threshold:
                self._in_speech = True
                start = max(0, self._pos - self.pad)
                self._speech_start = start
                self._silence_run = 0
                ev.append(VadEvent("speech_start", start, start, self._last_prob))
        else:
            if self._last_prob < self.end_threshold:
                self._silence_run += WINDOW
            else:
                self._silence_run = 0
            if self._silence_run >= self.min_silence or end - self._speech_start >= self.max_speech:
                self._in_speech = False
                stop = min(end + self.pad, self._pos + WINDOW)
                ev.append(VadEvent("speech_end", self._speech_start, stop, self._last_prob))
        self._pos = end
        return ev


class VadTask:
    """Async consumer of a PcmSink subscription emitting events to a callback.

    Also records the raw PCM of each speech segment (pad + 300 ms pre-roll
    included) so STT adapters can transcribe exactly what VAD heard without
    re-buffering. Segment audio is delivered on the VadEvent (audio field) and
    kept in last_segment; it is NOT sent over the control WS.
    """

    PRE_ROLL_MS = 300

    def __init__(
        self,
        queue: asyncio.Queue[bytes],
        vad: SileroVad,
        on_event: Callable[[VadEvent], Awaitable[None] | None],
    ) -> None:
        self._queue = queue
        self._vad = vad
        self._on_event = on_event
        self._task: asyncio.Task | None = None
        self.segments_seen = 0
        self.last_segment: VadEvent | None = None
        # recording state
        self._consumed = 0                      # samples fed from stream start
        self._ring: list[bytes] = []            # pre-roll chunks
        self._ring_samples = 0
        self._ring_max = self.PRE_ROLL_MS * SR // 1000
        self._rec: list[bytes] | None = None
        self._rec_start = 0                     # sample index of _rec[0]

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    # -- segment recording -------------------------------------------------------
    def _note_chunk(self, chunk: bytes) -> None:
        self._ring.append(chunk)
        self._ring_samples += len(chunk) // 2
        while self._ring_samples > self._ring_max and self._ring:
            self._ring_samples -= len(self._ring.pop(0)) // 2
        if self._rec is not None:
            self._rec.append(chunk)

    def _begin_rec(self, ev: VadEvent) -> None:
        seed = b"".join(self._ring)
        seed_start = self._consumed - len(seed) // 2
        self._rec_start = min(seed_start, ev.start_sample)
        self._rec = [seed]

    def _finish_rec(self, ev: VadEvent) -> VadEvent:
        raw = b"".join(self._rec or [])
        self._rec = None
        start = max(ev.start_sample, self._rec_start)
        end = min(ev.end_sample, self._rec_start + len(raw) // 2)
        audio = raw[(start - self._rec_start) * 2: (end - self._rec_start) * 2]
        return dataclasses.replace(ev, audio=audio)

    async def _run(self) -> None:
        while True:
            chunk = await self._queue.get()
            # ONNX inference is ~1 ms per 32 ms of audio on this CPU; keep it
            # inline, but yield after each chunk so the event loop stays fair.
            events = self._vad.push(chunk)
            self._note_chunk(chunk)
            # begin/finish recording around the emitted events (sample bookkeeping)
            out: list[VadEvent] = []
            for ev in events:
                if ev.kind == "speech_start":
                    self._begin_rec(ev)
                elif ev.kind == "speech_end":
                    ev = self._finish_rec(ev)
                    self.segments_seen += 1
                    self.last_segment = ev
                out.append(ev)
            for ev in out:
                if ev.kind == "speech_end":
                    log.debug("vad speech %.2f-%.2f s (p=%.2f, %d bytes)",
                              ev.start_sample / SR, ev.end_sample / SR, ev.prob, len(ev.audio))
                else:
                    log.debug("vad %s %.2f s (p=%.2f)", ev.kind, ev.start_sample / SR, ev.prob)
                result = self._on_event(ev)
                if result is not None:
                    await result
            self._consumed += len(chunk) // 2
            await asyncio.sleep(0)


def load_wav_pcm16k_mono(path: Path) -> bytes:
    """Test helper: read a 16 kHz mono s16 wav (fails loudly otherwise)."""
    with wave.open(str(path)) as w:
        if w.getframerate() != SR or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(f"need 16 kHz mono s16, got {w.getframerate()}/{w.getnchannels()}/{w.getsampwidth()}")
        return w.readframes(w.getnframes())
