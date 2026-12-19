"""Ollama-native LLM adapter using Ollama's native /api endpoints (ARCHITECTURE §6).

Honesty notes:
- Capabilities (tools/thinking/vision) are read from Ollama's own /api/show
  "capabilities" field when present — never assumed from the model name.
- Streaming is genuine NDJSON streaming (one JSON object per line, done marker).
- Cancellation = closing the HTTP stream (aclose on the async generator).
- Model pulls NEVER happen implicitly; pull() must be called explicitly.
- What is resident in memory comes from Ollama's own /api/ps (size_vram is its
  number, not an estimate from the model name); unload_model() makes the same
  request the `ollama stop` command makes.
"""
from __future__ import annotations

import json
import time

import httpx

from ..base import HealthReport, LLMCap, LLMProvider, ModelInfo
from ..failures import exception_label, human_cause, provider_body
from .toolcall import normalize_call


class ProviderError(RuntimeError):
    """Provider-side failure safe to surface to UI/logs (no secrets)."""


_DEFAULT_OPTION_KEYS = ("temperature", "top_p", "top_k", "repeat_penalty", "seed", "num_predict")


class OllamaLLM(LLMProvider):
    name = "ollama"
    capabilities = frozenset({
        LLMCap.STREAMING, LLMCap.CANCELLATION, LLMCap.MODEL_DISCOVERY, LLMCap.SETTINGS,
        LLMCap.MODEL_MEMORY,
    })

    def __init__(self, base_url: str = "http://localhost:11434",
                 client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(10.0, read=300.0, write=30.0, connect=5.0),
        )
        self._caps_cache: dict[str, list[str]] = {}

    # -- health ---------------------------------------------------------------
    async def test(self) -> HealthReport:
        t0 = time.perf_counter()
        try:
            r = await self._client.get("/api/version")
            r.raise_for_status()
            return HealthReport(ok=True, detail=f"version {r.json().get('version')}",
                                latency_ms=round((time.perf_counter() - t0) * 1000, 1))
        except Exception as exc:  # noqa: BLE001 - report, don't crash
            # Class name and a plain-English cause, never exc's own sentence: an
            # httpx failure text repeats the address it tried, and this detail is
            # what the provider page shows.
            return HealthReport(ok=False,
                                detail=f"{human_cause(exc, 'Ollama')} "
                                       f"({exception_label(exc)})",
                                latency_ms=round((time.perf_counter() - t0) * 1000, 1))

    # -- discovery ------------------------------------------------------------
    async def list_models(self) -> list[ModelInfo]:
        try:
            r = await self._client.get("/api/tags")
            r.raise_for_status()
            models = r.json().get("models") or []
            return [ModelInfo(id=m["name"], size_bytes=m.get("size")) for m in models]
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Ollama model list failed ({exception_label(exc)})") from exc

    async def model_capabilities(self, model: str) -> list[str]:
        """Reported capabilities from /api/show (cached). [] means 'not reported'."""
        if model in self._caps_cache:
            return self._caps_cache[model]
        try:
            r = await self._client.post("/api/show", json={"model": model})
            r.raise_for_status()
            caps = [str(c) for c in (r.json().get("capabilities") or [])]
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Ollama show failed for {model} ({exception_label(exc)})") from exc
        self._caps_cache[model] = caps
        return caps

    async def loaded_models(self) -> list[dict]:
        try:
            r = await self._client.get("/api/ps")
            r.raise_for_status()
            return r.json().get("models") or []
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Ollama ps failed ({exception_label(exc)})") from exc

    async def unload_model(self, model: str) -> None:
        """Ask Ollama to let go of a resident model (ADR-067).

        This is exactly what the `ollama stop <model>` command does: a generate
        request with no prompt and keep_alive=0. The reply comes back at once;
        the runner is released as that request lands, which is why the caller
        re-reads /api/ps afterwards and reports what it actually sees instead of
        claiming bytes back that it has not measured.
        """
        try:
            r = await self._client.post("/api/generate",
                                        json={"model": model, "keep_alive": 0})
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Ollama unload failed for {model} ({exception_label(exc)})") from exc

    # -- generation -----------------------------------------------------------
    def generate(self, messages: list[dict], *, model: str | None = None,
                 settings: dict | None = None,
                 tools: list[dict] | None = None):
        settings = settings or {}

        async def _gen():
            if not model:
                raise ProviderError("no model selected for Ollama")
            payload: dict = {"model": model, "messages": messages, "stream": True}
            options = {k: settings[k] for k in _DEFAULT_OPTION_KEYS if k in settings}
            if options:
                payload["options"] = options
            if "think" in settings:
                payload["think"] = bool(settings["think"])
            if tools:
                payload["tools"] = tools
            try:
                async with self._client.stream("POST", "/api/chat", json=payload) as resp:
                    if resp.status_code != 200:
                        # Scrubbed and capped: Ollama answers a bad request with its
                        # own sentence, and a proxy in front of it may answer with an
                        # HTML page quoting the request.
                        body = provider_body((await resp.aread()).decode(errors="replace"))
                        raise ProviderError(
                            f"Ollama chat HTTP {resp.status_code}: {body}")
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise ProviderError("malformed NDJSON line from Ollama") from exc
                        if obj.get("error"):
                            raise ProviderError(
                                f"Ollama: {provider_body(str(obj['error']))}")
                        msg = obj.get("message") or {}
                        delta = msg.get("content")
                        if delta:
                            yield {"text": delta}
                        for tc in msg.get("tool_calls") or []:
                            # Canonical shape (toolcall.py): Ollama's own calls already
                            # look like this, which is why this path always worked. What
                            # matters is that the arguments reach the guard as a dict —
                            # some Ollama builds hand back a JSON string, and a string
                            # would have been read as "no arguments at all".
                            yield {"tool_call": normalize_call(tc)}
                        if obj.get("done"):
                            yield {"done": True, "finish_reason": obj.get("done_reason") or "stop"}
                            return
            except httpx.HTTPError as exc:
                # A refused connection (Ollama not running on the host -- measured on
                # a real box) or a stream that dies mid-turn arrives as raw
                # httpx.ConnectError. Every other failure in this adapter is reported
                # as ProviderError so the turn can say so out loud; this one was not,
                # which ended the turn in silence. Named by class only, because
                # httpx's own text repeats the base URL, and a URL does not belong in
                # an event on screen.
                raise ProviderError(
                    f"Ollama request failed: {exception_label(exc)}") from exc
        return _gen()

    # -- explicit model pull (never implicit) ----------------------------------
    async def pull(self, model: str):
        """Async generator of progress dicts: {status, completed, total, digest?}."""
        async with self._client.stream("POST", "/api/pull",
                                       json={"name": model, "stream": True}) as resp:
            if resp.status_code != 200:
                body = provider_body((await resp.aread()).decode(errors="replace"))
                raise ProviderError(f"Ollama pull HTTP {resp.status_code}: {body}")
            async for line in resp.aiter_lines():
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    raise ProviderError(
                        f"Ollama pull: {provider_body(str(obj['error']))}")
                yield {k: obj.get(k) for k in ("status", "completed", "total", "digest")}
                if obj.get("done"):
                    return

    async def shutdown(self) -> None:
        await self._client.aclose()
