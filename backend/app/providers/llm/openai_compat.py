"""OpenAI-compatible chat-completions LLM (``POST {base}/v1/chat/completions``).

One adapter covers LM Studio, llama.cpp's HTTP server, vLLM, LocalAI, OpenAI and
any relay that speaks the same SSE shape. Ollama keeps its own native adapter
(``ollama.py``), where the real model management (pull/status) lives.

Tool calling is never assumed: the *configuration* declares it and the
connection test verifies the declaration by actually sending a tool schema
(ADR-005 — capabilities come from reality, not from a guess).
"""
from __future__ import annotations

import json
import logging

import httpx

from ..base import HealthReport, LLMCap, LLMProvider, ModelInfo
from ..llm.ollama import ProviderError

log = logging.getLogger("locfinch.llm.openai_compat")

DEFAULT_MODEL = "gpt-4o-mini"  # illustrative default only; the user picks a model
TEST_MODEL_TIMEOUT = httpx.Timeout(45.0, connect=5.0)


class OpenAICompatLLM(LLMProvider):
    name = "openai_compat_llm"
    capabilities = frozenset({LLMCap.STREAMING, LLMCap.CANCELLATION,
                              LLMCap.MODEL_DISCOVERY, LLMCap.SETTINGS})

    def __init__(self, base_url: str, *, api_key: str = "", model: str = "",
                 tools: bool = False, name: str = "") -> None:
        if not base_url:
            raise ValueError("an OpenAI-compatible LLM configuration needs a base URL")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_id = model
        self.tools_declared = tools
        if tools:
            self.capabilities = self.capabilities | {LLMCap.TOOLS}
        if name:
            self.name = name

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    async def list_models(self) -> list[ModelInfo]:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as c:
                r = await c.get(f"{self.base_url}/v1/models", headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProviderError(f"model list failed: {exc}") from exc
        if r.status_code in (401, 407):
            raise ProviderError("credential rejected by this endpoint")
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code} on /v1/models: {r.text[:200]}")
        try:
            data = r.json().get("data", [])
        except (ValueError, AttributeError):
            raise ProviderError("model list response was not the expected JSON shape")
        out = []
        for m in data:
            if isinstance(m, dict) and m.get("id"):
                out.append(ModelInfo(id=str(m["id"]), supports_tools=None))
        return out

    async def _chat(self, payload: dict, timeout: httpx.Timeout) -> None:
        """Shared streaming entry point: yields parsed SSE event dicts."""
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                async with c.stream("POST", f"{self.base_url}/v1/chat/completions",
                                    headers=self._headers(), json=payload) as r:
                    if r.status_code in (401, 407):
                        raise ProviderError("credential rejected by this endpoint")
                    if r.status_code != 200:
                        body = (await r.aread()).decode("utf-8", "replace")
                        raise ProviderError(f"HTTP {r.status_code}: {body[:300]}")
                    async for line in r.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        chunk = line[5:].strip()
                        if chunk == "[DONE]":
                            return
                        try:
                            yield json.loads(chunk)
                        except json.JSONDecodeError as exc:
                            raise ProviderError("malformed SSE line from this endpoint") from exc
        except httpx.HTTPError as exc:
            # Same honesty rule as the Ollama adapter: a connection that is refused
            # or dropped is a provider failure the turn must be able to say out loud,
            # not an exception that ends the turn in silence. Class name only -- the
            # URL may carry a key in its query string, and neither belongs in an event.
            raise ProviderError(
                f"request to this endpoint failed: {exc.__class__.__name__}") from exc

    def generate(self, messages: list[dict], *, model: str | None = None,
                 settings: dict | None = None,
                 tools: list[dict] | None = None):
        async def _gen() -> None:
            chosen = model or self.model_id
            if not chosen:
                raise ProviderError("no model selected for this provider configuration")
            payload = {"model": chosen, "messages": messages, "stream": True}
            s = settings or {}
            for key in ("temperature", "top_p", "max_tokens"):
                if s.get(key) is not None:
                    payload[key] = s[key]
            if s.get("top_k") is not None:
                log.info("top_k is not part of the OpenAI-compatible interface; ignored")
            if tools and LLMCap.TOOLS in self.capabilities:
                payload["tools"] = tools
            calls: dict[int, dict] = {}
            finish = None
            async for ev in self._chat(payload, TEST_MODEL_TIMEOUT):
                choice = (ev.get("choices") or [{}])[0]
                if delta := choice.get("delta"):
                    if text := delta.get("content"):
                        yield {"text": text}
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] = fn["name"]
                        slot["arguments"] += fn.get("arguments") or ""
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
            for idx in sorted(calls):
                slot = calls[idx]
                if not slot["name"]:
                    continue
                try:
                    args = json.loads(slot["arguments"]) if slot["arguments"] else {}
                except json.JSONDecodeError:
                    args = {}
                yield {"tool_call": {"name": slot["name"], "arguments": args}}
            yield {"done": True, "finish_reason": finish or "stop"}
        return _gen()

    async def test(self) -> HealthReport:
        detail = []
        try:
            models = await self.list_models()
        except ProviderError as exc:
            return HealthReport(ok=False, detail=str(exc))
        detail.append(f"key accepted, {len(models)} model(s) listed")
        if not models:
            return HealthReport(ok=False, detail="; ".join(detail + ["no models available"]))
        chosen = self.model_id or models[0].id
        if self.model_id and self.model_id not in [m.id for m in models]:
            detail.append(f"selected model {self.model_id!r} is not offered by this endpoint")
            return HealthReport(ok=False, detail="; ".join(detail))
        try:
            deltas = 0
            async for ev in self.generate(
                [{"role": "user", "content": "Reply with the single word: ready"}],
                model=chosen, settings={"max_tokens": 8},
            ):
                if "text" in ev:
                    deltas += 1
                if ev.get("done"):
                    break
            if deltas == 0:
                detail.append("generation produced no text deltas (server may not stream)")
            else:
                detail.append(f"generation ok: {deltas} streamed delta(s)")
        except ProviderError as exc:
            return HealthReport(ok=False, detail="; ".join(detail + [str(exc)]))
        if self.tools_declared:
            probe = [{"name": "probe_tool", "description": "probe",
                      "input_schema": {"type": "object", "properties": {}}}]
            try:
                got = None
                async for ev in self.generate(
                    [{"role": "user", "content": "Use the probe tool."}],
                    model=chosen, settings={"max_tokens": 16}, tools=probe,
                ):
                    if "tool_call" in ev:
                        got = ev["tool_call"]["name"]
                        break
                    if ev.get("done"):
                        break
                detail.append("tool calling verified (server answered a tool call)"
                              if got else "declared tool calling but this call returned prose only")
            except ProviderError as exc:
                return HealthReport(ok=False, detail="; ".join(
                    detail + [f"tool-calling declaration failed: {exc}"]))
        return HealthReport(ok=True, detail="; ".join(detail))

    async def shutdown(self) -> None:
        return None
