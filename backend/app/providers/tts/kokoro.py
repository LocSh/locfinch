"""Kokoro TTS adapter — speaks to a Kokoro-FastAPI server the maintainer runs locally.

Verified live  against the maintainer's LAN box (Kokoro TTS API 0.10.0):
  GET  /v1/audio/voices  -> {"voices": [{"id","name",...} x72], "default_voice": ...}
  POST /v1/audio/speech  -> audio/wav, 16-bit mono at the server's own rate
                            (24 000 Hz on the verified box — read from the WAV
                            header, never assumed), content-type audio/pcm is also
                            offered but carries no rate, so we ask for the WAV.

The box answers ONE request per phrase (0.39 s for one sentence, 0.64 s for three,
measured), so this adapter splits the text into sentences and issues one request
each: the downlink starts playing sentence one while sentence two is still being
rendered. It therefore does NOT advertise streaming_audio (the server has no
chunked response) — the pipeline frames each finished buffer.

Data-chunk sizes in this server's WAV headers are a placeholder (0x7fffffff), so
the PCM slice is clamped to the bytes actually received; the rate comes from the
fmt chunk. Resampling to the internal 16 kHz downlink rate uses the same libav
converter as the mic uplink (see piper.py).
"""
from __future__ import annotations

import asyncio
import logging
import re
import struct

import av
import httpx
import numpy as np

from ..base import AudioChunk, HealthReport, TTSProvider, TTSCap, VoiceInfo

log = logging.getLogger("locfinch.tts.kokoro")

INTERNAL_RATE = 16_000
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
MAX_SENTENCE_CHARS = 240
DEFAULT_MODEL = "kokoro"


def _wav_params(raw: bytes) -> tuple[int, int, bytes]:
    """(rate, channels, pcm) from a WAV body, tolerant of the bogus data size."""
    i = raw.find(b"fmt ")
    if i < 0 or len(raw) < i + 28:
        raise ValueError("server did not send a WAV body")
    fmt, chans, rate, byte_rate, _align, width = struct.unpack_from("<HHIIHH", raw, i + 8)
    if fmt != 1 or width != 16:
        raise ValueError(f"WAV body is format {fmt} / {width}-bit, expected uncompressed 16-bit")
    if byte_rate != rate * chans * (width // 8):
        raise ValueError(f"WAV fmt chunk is inconsistent: {rate} Hz x{chans} x{width}-bit "
                         f"vs byte_rate {byte_rate}")
    j = raw.find(b"data", i + 8)
    if j < 0:
        raise ValueError("WAV body has no data chunk")
    declared = struct.unpack_from("<I", raw, j + 4)[0]
    pcm = raw[j + 8:]
    if 0 < declared < len(pcm):
        pcm = pcm[:declared]
    return rate, chans, pcm


class KokoroTTS(TTSProvider):
    name = "kokoro"
    capabilities = frozenset({TTSCap.VOICE_SELECT, TTSCap.VOICE_DISCOVERY,
                              TTSCap.FORMAT, TTSCap.CANCELLATION})
    consumes_settings: tuple[str, ...] = ("speed",)  # sent as "speed" per request

    def __init__(self, base_url: str, *, voice: str = "", model: str = DEFAULT_MODEL,
                 speed: float = 1.0) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.voice = voice
        self.model = model or DEFAULT_MODEL
        self.speed = speed
        self._voices: list[VoiceInfo] | None = None
        self._default_voice: str = ""

    # -- lifecycle -----------------------------------------------------------------
    async def test(self) -> HealthReport:
        if not self.base_url:
            return HealthReport(ok=False, detail="LF_TTS_BASE_URL not set")
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                t0 = asyncio.get_running_loop().time()
                r = await c.get(f"{self.base_url}/health")
                ms = (asyncio.get_running_loop().time() - t0) * 1000
        except Exception as exc:
            return HealthReport(ok=False, detail=f"Kokoro server unreachable: {exc.__class__.__name__}")
        if r.status_code != 200:
            return HealthReport(ok=False, detail=f"GET /health -> {r.status_code}")
        return HealthReport(ok=True, detail=f"Kokoro server answering at {self.base_url}",
                            latency_ms=round(ms, 1))

    async def shutdown(self) -> None:
        self._voices = None

    # -- provider surface ------------------------------------------------------------
    async def list_voices(self) -> list[VoiceInfo]:
        if self._voices is not None:
            return self._voices
        if not self.base_url:
            return []
        try:
            async with httpx.AsyncClient(timeout=10.0) as c:
                r = await c.get(f"{self.base_url}/v1/audio/voices")
                r.raise_for_status()
            body = r.json()
        except Exception as exc:
            log.warning("kokoro: voice list unavailable: %s", exc.__class__.__name__)
            return []
        infos = [VoiceInfo(id=v["id"]) for v in body.get("voices", []) if v.get("id")]
        self._voices = infos
        self._default_voice = body.get("default_voice") or ""
        return infos

    async def _ensure_voice(self) -> str:
        """The voice to ask for: LF_TTS_VOICE if set, else the server's own default."""
        if self.voice:
            return self.voice
        if not self._default_voice:
            await self.list_voices()
        return self._default_voice

    async def synthesize(self, text: str, *, voice: str | None = None,
                         settings: dict | None = None):
        base = settings or {}
        want_voice = voice or base.get("voice") or self.voice or await self._ensure_voice()
        speed = float(base.get("speed", self.speed))
        sentences = [s.strip() for s in SENT_SPLIT.split(text) if s.strip()]
        if not sentences:
            return
        async with httpx.AsyncClient(timeout=60.0) as c:
            for s in sentences:
                for piece in (s[i:i + MAX_SENTENCE_CHARS] for i in
                              range(0, len(s), MAX_SENTENCE_CHARS)):
                    r = await c.post(f"{self.base_url}/v1/audio/speech",
                                     json={"model": self.model, "input": piece,
                                           "voice": want_voice, "response_format": "wav",
                                           "speed": speed})
                    r.raise_for_status()
                    rate, chans, pcm = _wav_params(r.content)
                    if chans != 1 or rate != INTERNAL_RATE:
                        # Fresh resampler per request: flushing one and reusing it
                        # leaves libav at EOF (verified off-network).
                        resampler = av.AudioResampler(format="s16", layout="mono",
                                                      rate=INTERNAL_RATE)
                        arr = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)
                        frame = av.AudioFrame.from_ndarray(arr, format="s16", layout="mono")
                        frame.sample_rate = rate
                        for out in resampler.resample(frame):
                            data = out.to_ndarray().tobytes()
                            if data:
                                yield AudioChunk(pcm16=data, sample_rate=INTERNAL_RATE)
                        for out in resampler.resample(None):
                            data = out.to_ndarray().tobytes()
                            if data:
                                yield AudioChunk(pcm16=data, sample_rate=INTERNAL_RATE)
                    else:
                        yield AudioChunk(pcm16=pcm, sample_rate=INTERNAL_RATE)
