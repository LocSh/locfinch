"""OpenAI-compatible text-to-speech (``POST {base}/v1/audio/speech``).

Covers OpenAI's own TTS, and the many local servers that answer the same call
with a WAV/PCM body. Kokoro has its own adapter (``kokoro.py``), which knows
that server's quirks; this one stays generic: it asks for WAV and reads the
rate from the WAV header instead of assuming one.

No provider here claims ``streaming_audio``: the response is one finished audio
body per request. The pipeline still starts playback early because *sentences*
are requested one at a time (see core/speak.py) — sentence-incremental, never
advertised as native TTS streaming.
"""
from __future__ import annotations

import asyncio
import logging
import re

import httpx
import numpy as np
import av

from ..base import AudioChunk, HealthReport, TTSProvider, TTSCap, VoiceInfo
from ..failures import exception_label, provider_body, redact_url, scrub_secrets
from ..tts.kokoro import _wav_params  # shared tolerant WAV header parsing

log = logging.getLogger("locfinch.tts.openai_compat")

INTERNAL_RATE = 16_000
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
MAX_PIECE_CHARS = 240
DEFAULT_MODEL = "tts-1"  # illustrative; the user picks the model the server offers


class OpenAICompatTTS(TTSProvider):
    name = "openai_compat_tts"
    capabilities = frozenset({TTSCap.VOICE_SELECT, TTSCap.FORMAT, TTSCap.CANCELLATION})
    consumes_settings: tuple[str, ...] = ("speed",)  # sent as "speed" in the body

    def __init__(self, base_url: str, *, api_key: str = "", model: str = DEFAULT_MODEL,
                 voice: str = "", speed: float = 1.0, name: str = "") -> None:
        if not base_url:
            raise ValueError("an OpenAI-compatible TTS configuration needs an endpoint URL")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model or DEFAULT_MODEL
        self.voice = voice
        self.speed = speed
        self._voices: list[VoiceInfo] | None = None
        if name:
            self.name = name

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    async def test(self) -> HealthReport:
        detail = []
        t0 = asyncio.get_running_loop().time()
        try:
            async with httpx.AsyncClient(timeout=8.0) as c:
                r = await c.get(f"{self.base_url}/v1/models", headers=self._headers())
        except httpx.HTTPError as exc:
            # Class name and the scrubbed address, never exc's own text: httpx builds
            # it from the request URL, and a card that put its key in that URL would
            # print the key into a detail line the provider page shows (ADR-096).
            return HealthReport(ok=False,
                                detail="endpoint unreachable: connection attempts failed "
                                       f"at {redact_url(self.base_url)} "
                                       f"({exception_label(exc)})")
        ms = round((asyncio.get_running_loop().time() - t0) * 1000, 1)
        if r.status_code in (401, 407):
            return HealthReport(ok=False, detail="credential rejected by this endpoint")
        if r.status_code != 200:
            return HealthReport(ok=False, detail=f"HTTP {r.status_code} on /v1/models")
        detail.append(f"endpoint answering (HTTP {r.status_code})")
        listed = []
        try:
            listed = [m.get("id") for m in r.json().get("data", []) if isinstance(m, dict)]
        except (ValueError, AttributeError):
            listed = []
        if listed:
            detail.append(f"{len(listed)} model(s) listed")
            if self.model not in listed:
                detail.append(f"selected model {self.model!r} is not among them")
        # voice discovery (optional route; many servers have no such endpoint)
        voices = await self.list_voices()
        if voices:
            detail.append(f"{len(voices)} voices discovered")
            if self.voice and self.voice not in [v.id for v in voices]:
                detail.append(f"selected voice {self.voice!r} is not among them")
                return HealthReport(ok=False, detail="; ".join(detail), latency_ms=ms)
        else:
            detail.append("no voice-list route answered (voice names are used as typed)")
        # real speech probe: synthesize one short sentence and validate the audio
        try:
            chunks = []
            async for chunk in self.synthesize("Checking in.", settings={"speed": self.speed}):
                chunks.append(chunk)
        except Exception as exc:
            # The probe failure may be a RuntimeError this adapter raised carrying an
            # endpoint body; scrub before it lands in a stored detail line.
            return HealthReport(ok=False, detail="; ".join(
                detail + [f"speech probe failed ({exc.__class__.__name__}): "
                          f"{scrub_secrets(str(exc))}"]), latency_ms=ms)
        pcm = b"".join(c.pcm16 for c in chunks)
        samples = len(pcm) // 2
        voiced = int(np.count_nonzero(np.frombuffer(pcm, dtype=np.int16))
                     ) if pcm else 0
        if samples < 1600:
            return HealthReport(ok=False, detail="; ".join(
                detail + ["speech probe returned under 0.1 s of audio"]), latency_ms=ms)
        detail.append(f"speech probe ok: {samples / 16000:.2f} s, {voiced} non-zero samples")
        return HealthReport(ok=True, detail="; ".join(detail), latency_ms=ms)

    async def shutdown(self) -> None:
        self._voices = None

    async def list_voices(self) -> list[VoiceInfo]:
        if self._voices is not None:
            return self._voices
        try:
            async with httpx.AsyncClient(timeout=8.0) as c:
                r = await c.get(f"{self.base_url}/v1/audio/voices", headers=self._headers())
                r.raise_for_status()
            body = r.json()
        except Exception as exc:
            log.info("openai-compatible TTS: no voice-list route at this server (%s)",
                     exc.__class__.__name__)
            self._voices = []
            return self._voices
        raw = body.get("voices") or body.get("data") or []
        infos = [VoiceInfo(id=v["id"]) for v in raw if isinstance(v, dict) and v.get("id")]
        self._voices = infos
        if infos:
            # discovery proved at this moment: advertise it from now on
            self.capabilities = self.capabilities | {TTSCap.VOICE_DISCOVERY}
        return infos

    async def synthesize(self, text: str, *, voice: str | None = None,
                         settings: dict | None = None):
        base = settings or {}
        want_voice = voice or base.get("voice") or self.voice
        speed = float(base.get("speed", self.speed))
        pieces = [p.strip() for p in SENT_SPLIT.split(text) if p.strip()]
        pieces = [q for p in pieces for q in
                  (p[i:i + MAX_PIECE_CHARS] for i in range(0, len(p), MAX_PIECE_CHARS))]
        if not pieces:
            return
        async with httpx.AsyncClient(timeout=90.0) as c:
            for p in pieces:
                payload = {"model": self.model, "input": p, "response_format": "wav",
                           "speed": speed}
                if want_voice:
                    payload["voice"] = want_voice
                r = await c.post(f"{self.base_url}/v1/audio/speech",
                                 headers=self._headers(), json=payload)
                if r.status_code in (401, 407):
                    raise RuntimeError("credential rejected by this endpoint")
                if r.status_code != 200:
                    # provider_body: a relay's error page is quoted into an event the
                    # browser shows, so it is scrubbed, flattened and capped first
                    raise RuntimeError(
                        f"TTS HTTP {r.status_code}: {provider_body(r.text, 200)}")
                try:
                    rate, chans, pcm = _wav_params(r.content)
                except ValueError as exc:
                    raise RuntimeError(f"TTS body was not usable audio: {exc}") from exc
                if chans == 1 and rate == INTERNAL_RATE:
                    yield AudioChunk(pcm16=pcm, sample_rate=INTERNAL_RATE)
                    continue
                import av  # resample path only when the server picked another rate
                import numpy as np

                resampler = av.AudioResampler(format="s16", layout="mono", rate=INTERNAL_RATE)
                arr = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).reshape(1, -1)
                frame = av.AudioFrame.from_ndarray(arr, format="s16", layout="mono")
                frame.sample_rate = rate
                frame.channels = chans
                for out in resampler.resample(frame):
                    data = out.to_ndarray().tobytes()
                    if data:
                        yield AudioChunk(pcm16=data, sample_rate=INTERNAL_RATE)
                for out in resampler.resample(None):
                    data = out.to_ndarray().tobytes()
                    if data:
                        yield AudioChunk(pcm16=data, sample_rate=INTERNAL_RATE)
