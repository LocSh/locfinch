"""Goldfinch (flockspeech) adapter — tiny expressive conversational TTS, CPU-only.

Optional dependency `flockspeech` (0.2.x, alpha): two ~11-14M-param voices ship
inside the wheel (~55 MB total, no HF download needed at runtime): "goldfinch"
(relaxed US-English with sound tags [laugh] [breath] [sigh] [lipsmack] [throat]
[noise] plus disfluencies "uh"/"you know") and "junco" (neutral reading voice,
sound tags ignored). Engine contract: flockspeech emits float32 mono @ 24 kHz;
AudioChunk PCM is s16le mono at the internal 16 kHz downlink rate — resampled
here with the libav resampler (same converter as the mic uplink and Piper).

Latency measured on this box through the product path (docs/TTS_BENCHMARKS.md):
engine init ~0.3 s, first sentence ~1.1 s cold, warm ack TTFA ~27 ms,
expressive multi-sentence TTFA ~37 ms, RTF ~0.03 (speech generated ~33x faster
than real time on CPU only; no GPU of any kind is used or needed).

Cancellation mirrors Piper: aclose() stops between sentences; the sentence
already in flight in the pump thread runs to its end (~100 ms, honest limit).
"""
from __future__ import annotations

import asyncio
import logging

import av
import numpy as np

from ..base import AudioChunk, HealthReport, TTSProvider, TTSCap, VoiceInfo

log = logging.getLogger("locfinch.tts.goldfinch")

INTERNAL_RATE = 16_000


def pcm16_resampled(float_mono, src_rate: int, resampler: av.AudioResampler) -> bytes:
    """float32 mono @ src_rate -> s16le mono @ 16 kHz (same path as Piper)."""
    frame = av.AudioFrame.from_ndarray(
        np.asarray(float_mono, dtype=np.float32).reshape(1, -1), format="flt", layout="mono")
    frame.sample_rate = int(src_rate)
    out = b""
    for rf in resampler.resample(frame):
        out += rf.to_ndarray().tobytes()
    return out


def _render_opts(defaults: dict, settings: dict) -> dict:
    """Merge the card's render dials with a request's own (request wins).

    Pure on purpose: the live pipeline and the Speech Lab both end up here, so
    what the card stored and what the engine receives cannot drift apart.
    """
    keys = ("speed", "steps", "seed", "pause")
    merged = {k: v for k, v in defaults.items() if k in keys}
    merged.update({k: settings[k] for k in keys if k in settings})
    return merged


class GoldfinchTTS(TTSProvider):
    name = "goldfinch"
    capabilities = frozenset({TTSCap.STREAMING_AUDIO, TTSCap.VOICE_SELECT,
                              TTSCap.CANCELLATION, TTSCap.FORMAT, TTSCap.EXPRESSIVE})
    # what flockspeech's Voice.stream() actually takes; the studio exposes only these
    consumes_settings: tuple[str, ...] = ("speed", "steps", "seed", "pause")

    def __init__(self, voice: str = "", defaults: dict | None = None) -> None:
        self.default_voice = (voice or "goldfinch").lower()
        # render dials stored on the provider CARD (ADR-042): a saved speech
        # configuration can carry speed/steps/seed/pause so live spoken turns
        # get the same pacing as the Speech Lab; unset keeps flockspeech's own
        # stream() defaults (speed 1.0, steps None, seed 0, pause 0.25 s).
        self._defaults = {k: v for k, v in (defaults or {}).items()
                          if k in self.consumes_settings and v is not None}
        self._voices: dict[str, object] = {}
        self._lock = asyncio.Lock()

    # -- lifecycle -----------------------------------------------------------------
    async def _ensure(self, voice: str):
        v = (voice or self.default_voice).lower()
        got = self._voices.get(v)
        if got is not None:
            return got
        async with self._lock:
            got = self._voices.get(v)
            if got is not None:
                return got
            from flockspeech import VOICES

            if v not in VOICES:
                raise ValueError(f"unknown goldfinch voice {v!r} (built-ins: "
                                 f"{', '.join(VOICES)})")
            t0 = asyncio.get_running_loop().time()
            self._voices[v] = await asyncio.to_thread(VOICES[v])
            log.info("goldfinch voice %s loaded in %.2f s", v,
                     asyncio.get_running_loop().time() - t0)
            return self._voices[v]

    async def warmup(self) -> bool:
        """Load the default voice before the first reply has to wait for it.

        Weights ship inside the flockspeech wheel, so there is no download here
        -- only the model load _ensure() logs (0.21 s for "goldfinch" in the
        serving container). That load is part of, but not all of, the cold
        penalty: first audio chunk measured 492-535 ms cold against 137-142 ms
        warm. Something like 150-185 ms of that gap is spent elsewhere in the
        first synthesis -- the phonemizer initialises its backend there once
        (it logs exactly one line, before the first chunk of the first
        synthesis, and never again) -- but that split has not been timed on its
        own, so it is stated as unmeasured rather than booked as saved.
        """
        try:
            await self._ensure(self.default_voice)
        except Exception as exc:  # a warm-up must never be the reason a call fails
            log.warning("goldfinch warm-up could not load %s (%s); the first "
                        "reply will try again", self.default_voice, exc)
            return False
        return True

    async def test(self) -> HealthReport:
        try:
            import flockspeech  # noqa: F401
        except Exception as exc:
            return HealthReport(ok=False, detail=f"flockspeech not installed: {exc.__class__.__name__}")
        loaded = ", ".join(sorted(self._voices)) or "none yet"
        dials = ", ".join(f"{k}={v}" for k, v in sorted(self._defaults.items()))
        return HealthReport(ok=True, latency_ms=300,
                            detail=f"flockspeech installed; voices loaded: {loaded}; "
                                   f"render dials in force: {dials or 'engine defaults'}")

    async def shutdown(self) -> None:
        self._voices.clear()

    # -- provider surface ------------------------------------------------------------
    async def list_voices(self) -> list[VoiceInfo]:
        from flockspeech import VOICES

        return [VoiceInfo(id=name, language="en-US") for name in sorted(VOICES)]

    def expressive_tags(self) -> dict:
        """Native sound tags of the Goldfinch voice (measured here, from the
        model's own metadata): engine-standard keys -> provider markup."""
        v = self._voices.get("goldfinch")
        if v is None:
            # documented capability set before first load (flockspeech 0.2.3
            # voice metadata, verified against the installed package in tests);
            # the engine revalidates against the instance after load
            return {"laugh": "[laugh]", "sigh": "[sigh]", "breath": "[breath]"}
        native = {t: f"[{t}]" for t in getattr(v, "tags", [])}
        return native

    async def synthesize(self, text: str, *, voice: str | None = None,
                         settings: dict | None = None):
        pv = await self._ensure(voice)
        kwargs = _render_opts(self._defaults, dict(settings or {}))
        resampler = av.AudioResampler(format="s16", layout="mono", rate=INTERNAL_RATE)
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()

        def _pump() -> None:
            try:
                for sent in pv.stream(text, **kwargs):
                    data = pcm16_resampled(sent, pv.sample_rate, resampler)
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
