"""Piper TTS adapter (real speech). Optional dependency `piper-tts` (1.9.x).

Engine contract: AudioChunk PCM is s16le mono at the internal 16 kHz downlink
rate — Piper natively emits 22.05 kHz float mono, so output is resampled here
(libav resampler, same converter as the mic uplink). Voice weights (63 MB,
MIT/CC-BY for en_US-lessac-medium) download once into LF_DATA_DIR/tts-voices
on first use — same first-run pattern as faster-whisper; we do NOT bundle them.

piper.synthesize yields one float chunk per sentence (blocking CPU, warm RTF
~0.02 measured on this box — docs/TTS_EVALUATION.md); pumping it through a
thread keeps the event loop free and lets cancellation aclose the iterator
between chunks (an in-flight sentence thread runs to its end, ~50 ms — honest
limit, documented).
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import av
import numpy as np

from ..base import AudioChunk, HealthReport, TTSProvider, TTSCap, VoiceInfo

log = logging.getLogger("locfinch.tts.piper")

INTERNAL_RATE = 16_000


def pcm16_resampled(float_mono: np.ndarray, src_rate: int, resampler: av.AudioResampler) -> bytes:
    """float32 mono @ src_rate -> s16le mono @ 16 kHz."""
    frame = av.AudioFrame.from_ndarray(
        np.asarray(float_mono, dtype=np.float32).reshape(1, -1), format="flt", layout="mono")
    frame.sample_rate = int(src_rate)
    out = b""
    for rf in resampler.resample(frame):
        out += rf.to_ndarray().tobytes()
    return out


class PiperTTS(TTSProvider):
    name = "piper"
    capabilities = frozenset({TTSCap.STREAMING_AUDIO, TTSCap.VOICE_SELECT,
                              TTSCap.CANCELLATION, TTSCap.FORMAT})
    # per-synthesis settings this adapter actually consumes (truth: Piper's
    # stream call takes no speed/steps/seed/pause knob -> honest "not applied")
    consumes_settings: tuple[str, ...] = ()

    def __init__(self, voice: str, voice_dir: Path) -> None:
        self.voice = voice or "en_US-lessac-medium"
        self.voice_dir = Path(voice_dir)
        # One loaded PiperVoice per voice NAME, not one per adapter: a conversation
        # can ask for a different voice than the card was saved with (ADR-064), and
        # Piper binds the weight at load time, so the choice is honoured by loading
        # that weight here rather than by rebuilding the adapter.
        self._voices: dict[str, object] = {}
        self._lock = asyncio.Lock()

    # -- lifecycle -----------------------------------------------------------------
    def _model_path(self, voice: str | None = None) -> Path:
        return self.voice_dir / f"{voice or self.voice}.onnx"

    async def _ensure(self, voice: str | None = None):
        name = voice or self.voice
        got = self._voices.get(name)
        if got is not None:
            return got
        async with self._lock:
            got = self._voices.get(name)
            if got is not None:
                return got
            from piper_tts import PiperVoice
            import piper_tts.download_voices as dl

            if not self._model_path(name).exists():
                self.voice_dir.mkdir(parents=True, exist_ok=True)
                log.info("piper: downloading voice %s into %s (one-time, ~63 MB)",
                         name, self.voice_dir)
                await asyncio.to_thread(dl.download_voice, name, self.voice_dir)
            t0 = asyncio.get_running_loop().time()
            got = await asyncio.to_thread(PiperVoice.load, self._model_path(name))
            log.info("piper voice %s loaded in %.2f s (%d Hz native)",
                     name, asyncio.get_running_loop().time() - t0,
                     got.config.sample_rate)
            self._voices[name] = got
            return got

    async def test(self) -> HealthReport:
        try:
            import piper_tts  # noqa: F401
        except Exception as exc:
            return HealthReport(ok=False, detail=f"piper-tts not installed: {exc.__class__.__name__}")
        cached = self._model_path().exists()
        return HealthReport(ok=True,
                            detail=f"voice {self.voice} "
                                   + ("loaded" if self.voice in self._voices
                                      else ("cached on disk" if cached
                                            else "will download on first use")))

    async def warmup(self) -> bool:
        """Bind the voice weight before the first reply has to wait for it.

        This calls _ensure(), the very call the first synthesis makes, so
        warming is not a second path that can drift away from the real one: one
        load per voice name, and _ensure() already logs how long the load took
        (0.19 s and 0.22 s for en_US-lessac-medium in the serving container,
        measured; first audio chunk 334-378 ms cold against 72-89 ms warm).
        A voice that is not on the volume yet gets fetched here rather than in
        the middle of the first sentence -- the same one-time download, moved to
        the moment a person is still connecting.
        """
        try:
            await self._ensure()
        except Exception as exc:  # a warm-up must never be the reason a call fails
            log.warning("piper warm-up could not load %s (%s); the first reply "
                        "will try again", self.voice, exc)
            return False
        return True

    async def shutdown(self) -> None:
        self._voices.clear()

    # -- provider surface ------------------------------------------------------------
    async def list_voices(self) -> list[VoiceInfo]:
        infos: list[VoiceInfo] = []
        if self.voice_dir.exists():
            for p in sorted(self.voice_dir.glob("*.onnx")):
                infos.append(VoiceInfo(id=p.stem, language=None))
        return infos

    async def synthesize(self, text: str, *, voice: str | None = None,
                         settings: dict | None = None):
        pv = await self._ensure(voice)
        resampler = av.AudioResampler(format="s16", layout="mono", rate=INTERNAL_RATE)
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()  # per-sentence chunks; bounded not needed

        def _pump() -> None:
            try:
                for ch in pv.synthesize(text):
                    data = pcm16_resampled(ch.audio_float_array, ch.sample_rate, resampler)
                    if data:
                        loop.call_soon_threadsafe(q.put_nowait, data)
                tail = b"".join(f.to_ndarray().tobytes() for f in resampler.resample(None))
                if tail:
                    loop.call_soon_threadsafe(q.put_nowait, tail)
            except Exception as exc:
                loop.call_soon_threadsafe(q.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(q.put_nowait, None)

        task = asyncio.create_task(asyncio.to_thread(_pump))
        try:
            while True:
                item = await q.get()
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                yield AudioChunk(pcm16=item, sample_rate=INTERNAL_RATE)
        finally:
            await task
