"""OpenAI-compatible speech-to-text (``POST {base}/v1/audio/transcriptions``).

One adapter covers the hosted OpenAI Whisper API *and* local servers that speak
the same multipart form (a user's own faster-whisper server, LocalAI, a relay).
Segment mode only: the finished VAD segment is posted once and one transcript
returns. This is **not** streaming STT — no partial words while you speak — and
`capabilities` deliberately omits PARTIALS / STREAMING_INPUT so nothing can be
advertised as such (ADR-005).

Hosted vs local is a property of the endpoint, not of the adapter: an https
endpoint normally needs a key, a LAN endpoint usually does not. The manager
validates that pairing (see core/providercfg.py) and the connection test says
which one failed — "no key set" versus "endpoint unreachable".
"""
from __future__ import annotations

import io
import logging
import wave

import httpx

from .base import SegmentSTT
from ..base import HealthReport
from ..failures import exception_label, provider_body, redact_url
from ..llm.ollama import ProviderError

log = logging.getLogger("locfinch.stt.openai_compat")

DEFAULT_MODEL = "whisper"
# OpenAI's own upload limit; larger segments are chunked by VAD long before this.
MAX_SEGMENT_SECONDS = 25.0


class OpenAICompatSTT(SegmentSTT):
    name = "openai_compat_stt"
    capabilities = frozenset()  # segment finals only: no PARTIALS, no STREAMING_INPUT
    is_streaming = False

    def __init__(self, base_url: str, *, api_key: str = "", model: str = DEFAULT_MODEL,
                 language: str = "", name: str = "") -> None:
        if not base_url:
            raise ValueError("an OpenAI-compatible STT configuration needs an endpoint URL")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_id = model or DEFAULT_MODEL
        self.language = language
        if name:
            self.name = name

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _wav(self, pcm16_mono_16k: bytes) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm16_mono_16k)
        return buf.getvalue()

    async def transcribe(self, pcm16_mono_16k: bytes) -> str:
        samples = len(pcm16_mono_16k) // 2
        if samples > int(MAX_SEGMENT_SECONDS * 16000):
            log.warning("stt segment too long for one request (%.1f s), truncating",
                        samples / 16000)
            pcm16_mono_16k = pcm16_mono_16k[: int(MAX_SEGMENT_SECONDS * 16000) * 2]
        data = {"model": self.model_id, "response_format": "json", "temperature": "0"}
        if self.language:
            data["language"] = self.language
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as c:
                r = await c.post(f"{self.base_url}/v1/audio/transcriptions",
                                 headers=self._headers(),
                                 data=data,
                                 files={"file": ("segment.wav", self._wav(pcm16_mono_16k),
                                                "audio/wav")})
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"STT request timed out at {redact_url(self.base_url)}") from exc
        except httpx.HTTPError as exc:
            # The address, scrubbed of any credential, because the operator has to
            # know which of their endpoints died — but never exc's own text, which
            # httpx builds from the request URL (ADR-096).
            raise ProviderError(
                f"STT request failed at {redact_url(self.base_url)} "
                f"({exception_label(exc)})") from exc
        if r.status_code == 401 or r.status_code == 407:
            raise ProviderError(f"STT endpoint rejected the credential (HTTP {r.status_code})")
        if r.status_code != 200:
            raise ProviderError(f"STT HTTP {r.status_code}: {provider_body(r.text, 200)}")
        try:
            body = r.json()
        except ValueError as exc:
            raise ProviderError("STT response was not JSON") from exc
        text = body.get("text", "")
        if not isinstance(text, str):
            raise ProviderError("STT response field 'text' was not a string")
        return text.strip()

    async def test(self) -> HealthReport:
        """Reachability + credential + model availability + a real transcription.

        The transcription probe is silence, which is legitimate: a working server
        answers 200 with empty text, and the HTTP status alone already separates
        a dead endpoint from a bad key. Nothing here is claimed as streaming.
        """
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0)) as c:
                r = await c.get(f"{self.base_url}/v1/models", headers=self._headers())
        except httpx.TimeoutException:
            return HealthReport(ok=False,
                                detail="endpoint unreachable: connection attempt timed "
                                       f"out at {redact_url(self.base_url)}")
        except httpx.HTTPError as exc:
            return HealthReport(ok=False,
                                detail="endpoint unreachable: connection attempts failed "
                                       f"at {redact_url(self.base_url)} "
                                       f"({exception_label(exc)})")
        if r.status_code in (401, 407):
            return HealthReport(ok=False, detail="credential rejected by this endpoint")
        if r.status_code != 200:
            return HealthReport(ok=False, detail=f"HTTP {r.status_code} on /v1/models")
        detail = f"key accepted (HTTP {r.status_code})"
        try:
            ids = [m.get("id") for m in r.json().get("data", []) if isinstance(m, dict)]
        except (ValueError, AttributeError):
            ids = []
        if ids:
            detail += f"; {len(ids)} model(s) listed"
            if self.model_id not in ids:
                detail += f" — note: {self.model_id!r} is not among them"
        else:
            detail += "; server listed no models (some servers hide this route)"
        # real transcription probe (20 ms of silence)
        try:
            text = await self.transcribe(b"\x00\x00" * 320)
            detail += f"; transcription probe ok (reply {len(text)!r} chars)"
        except ProviderError as exc:
            return HealthReport(ok=False, detail=f"transcription probe failed: {exc}")
        return HealthReport(ok=True, detail=detail)

    async def shutdown(self) -> None:
        return None
