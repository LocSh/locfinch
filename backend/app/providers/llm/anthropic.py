"""Anthropic-native LLM adapter (``POST {base}/v1/messages``).

The API was read, not remembered. Pages consulted for this adapter:

- https://platform.claude.com/docs/en/api/messages/create — ``POST /v1/messages``:
  body ``model``/``messages``/``max_tokens`` (the first three inputs the reference
  lists without the word "optional"), ``system`` as a separate top-level field,
  ``stream``, ``stop_sequences``, and tools as ``name``/``description``/``input_schema``.
- https://platform.claude.com/docs/en/build-with-claude/streaming — named SSE events:
  ``message_start``, ``content_block_start``/``content_block_delta``
  (``text_delta`` / ``input_json_delta``) /``content_block_stop``, ``message_delta``
  carrying ``stop_reason``, ``message_stop``, ``ping``, and in-stream ``error``.
- https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons — the
  ``stop_reason`` values (``end_turn``, ``max_tokens``, ``stop_sequence``,
  ``tool_use``, ``pause_turn``, ``refusal``, ``model_context_window_exceeded``).
- https://platform.claude.com/docs/en/api/errors — 401 is ``authentication_error``
  ("an API key that's malformed, revoked, or expired"), 403 ``permission_error``.
- https://platform.claude.com/docs/en/api/versioning — the ``anthropic-version``
  header is required, and the version its own examples print is ``2026-10-21``.
- https://platform.claude.com/docs/en/api/http/beta/models/list — ``GET /v1/models``,
  paginated with ``limit``/``after_id``/``has_more``/``last_id``.

Honesty notes:
- Native shape only. There is no ``/v1/chat/completions`` fallback here and nothing
  in this module speaks the OpenAI body; the OpenAI-compatible route to a Claude
  model stays in ``openai_compat.py`` with that service's own address.
- ``max_tokens`` is required by the reference, so a settings block that carries none
  gets ``DEFAULT_MAX_TOKENS`` — the 1024 the reference's own examples send.
- ``temperature``/``top_p``/``top_k`` are NEVER sent. The versioning page states that
  on API version ``2026-10-21`` "the ``temperature``, ``top_p``, and ``top_k`` request
  parameters are removed. A request that sends any of them returns a 400 error on
  every model." The profile's sampling dials (see core.profiles) are therefore
  dropped here on purpose, and ``test()`` says so in its detail line.
- Tool calling is declared by the configuration and verified by ``test()`` (ADR-005):
  a ``tool_call`` is reported only when a ``tool_use`` content block really arrived.
- The engine's tool-result turn (``{"role": "tool", "tool_name": ..., "content": ...}``)
  carries no Anthropic ``tool_use_id``, so it cannot become a native ``tool_result``
  block. It is re-sent as an ordinary user line and the assistant turn that only
  carried tool calls is dropped; that is a real loss, stated rather than hidden.
- Model listing reads only the fields the models page documents; ``supports_tools``
  stays ``None`` (unknown) because this adapter verifies tool use instead of
  trusting a capability field.
"""
from __future__ import annotations

import json
import logging

import httpx

from ..base import HealthReport, LLMCap, LLMProvider, ModelInfo
from ..llm.ollama import ProviderError

log = logging.getLogger("locfinch.llm.anthropic")

DEFAULT_BASE_URL = "https://api.anthropic.com"
# the anthropic-version its own examples print (docs/en/api/versioning); the header
# itself is required, so it is a constant here rather than something to guess at
ANTHROPIC_VERSION = "2026-10-21"
DEFAULT_MAX_TOKENS = 1024  # the value the Messages reference sends in its examples
LIST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
CHAT_TIMEOUT = httpx.Timeout(45.0, connect=5.0)
_MODEL_PAGE_LIMIT = 1000  # the models page's own maximum
_MODEL_PAGES = 5  # bound on following the cursor, so a bad page cannot loop forever

# stop_reason -> the finish_reason the orchestrator already handles. The left-hand
# values are the ones the stop-reasons page lists; anything new it does not know
# passes through unchanged rather than being renamed into a guess.
_FINISH_REASON = {"end_turn": "stop", "max_tokens": "length",
                  "stop_sequence": "stop_sequence", "tool_use": "tool_use"}


class AnthropicLLM(LLMProvider):
    name = "anthropic"
    capabilities = frozenset({LLMCap.STREAMING, LLMCap.CANCELLATION,
                              LLMCap.MODEL_DISCOVERY, LLMCap.SETTINGS})

    def __init__(self, base_url: str, *, api_key: str = "", model: str = "",
                 tools: bool = False, name: str = "") -> None:
        if not base_url:
            raise ValueError("an Anthropic LLM configuration needs a base URL")
        if not api_key:
            raise ValueError("an Anthropic LLM configuration needs an API key from that console")
        # accept the endpoint with or without the /v1 suffix and never double it
        base = base_url.strip().rstrip("/")
        self.base_url = base[:-3] if base.endswith("/v1") else base
        self.api_key = api_key
        self.model_id = model
        self.tools_declared = tools
        if tools:
            self.capabilities = self.capabilities | {LLMCap.TOOLS}
        if name:
            self.name = name

    def _headers(self) -> dict:
        # the three headers the Messages reference's own cURL example sends
        return {"x-api-key": self.api_key, "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json"}

    # -- discovery ------------------------------------------------------------
    async def list_models(self) -> list[ModelInfo]:
        """GET /v1/models, following that page's own limit/after_id cursor."""
        out: list[ModelInfo] = []
        after = ""
        try:
            async with httpx.AsyncClient(timeout=LIST_TIMEOUT) as c:
                for _ in range(_MODEL_PAGES):
                    params = {"limit": _MODEL_PAGE_LIMIT}
                    if after:
                        params["after_id"] = after
                    r = await c.get(f"{self.base_url}/v1/models",
                                    headers=self._headers(), params=params)
                    if r.status_code in (401, 403):
                        raise ProviderError("credential rejected by this endpoint")
                    if r.status_code != 200:
                        raise ProviderError(f"HTTP {r.status_code} on /v1/models: {r.text[:200]}")
                    try:
                        page = r.json()
                    except ValueError as exc:
                        raise ProviderError(
                            "model list response was not the expected JSON shape") from exc
                    for m in page.get("data") or []:
                        if isinstance(m, dict) and m.get("id"):
                            # supports_tools stays None: this adapter verifies tool
                            # use, it does not infer it from a listing
                            out.append(ModelInfo(id=str(m["id"]), supports_tools=None))
                    if not page.get("has_more") or not page.get("last_id"):
                        break
                    after = str(page["last_id"])
        except httpx.HTTPError as exc:
            raise ProviderError(f"model list failed: {exc}") from exc
        return out

    # -- request body ---------------------------------------------------------
    def _messages(self, messages: list[dict]) -> tuple[str, list[dict]]:
        """Split the engine's history into (system text, Anthropic messages).

        The reference keeps the system prompt out of ``messages``, in the top-level
        ``system`` field, and ``messages`` entries carry a user/assistant role. The
        docs also say consecutive user or assistant turns are combined into one turn,
        so the alternation is left to the API."""
        system_parts: list[str] = []
        chat: list[dict] = []
        for m in messages:
            role = m.get("role")
            content = m.get("content") or ""
            if role == "system":
                if content:
                    system_parts.append(str(content))
            elif role in ("user", "assistant"):
                if role == "assistant" and not content and m.get("tool_calls"):
                    continue  # an assistant turn that only carried tool calls
                chat.append({"role": role, "content": content})
            elif role == "tool":
                # no Anthropic tool_use_id to hang this on (see the module docstring),
                # so the result returns as plain user text naming the tool
                chat.append({"role": "user",
                             "content": f"Result of the {m.get('tool_name') or 'tool'} "
                                        f"call: {content}"})
        return "\n\n".join(system_parts), chat

    def _tools(self, tools: list[dict]) -> list[dict]:
        """Engine tool cards -> the native {name, description, input_schema} shape.

        core.ha_tools builds OpenAI-shaped cards ({"type": "function", "function":
        {..., "parameters": {...}}}); the Messages reference wants name/description/
        input_schema at the top level, so the card is unwrapped rather than sent as-is."""
        out: list[dict] = []
        for t in tools:
            if not isinstance(t, dict):
                continue
            card = t.get("function") if isinstance(t.get("function"), dict) else t
            name = str(card.get("name") or "")
            if not name:
                continue
            entry = {"name": name,
                     "description": str(card.get("description") or "")}
            entry["input_schema"] = (card.get("input_schema") or card.get("parameters")
                                     or {"type": "object", "properties": {}})
            out.append(entry)
        return out

    async def _stream(self, payload: dict, timeout: httpx.Timeout):
        """Shared streaming entry point: yields parsed SSE event dicts.

        The streaming page says each event's data carries the same type as its SSE
        event name, so the data lines alone are enough to dispatch on."""
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                async with c.stream("POST", f"{self.base_url}/v1/messages",
                                    headers=self._headers(), json=payload) as r:
                    if r.status_code in (401, 403):
                        # 401 authentication_error / 403 permission_error on the errors
                        # page; the key is never echoed, only the fact that it failed
                        raise ProviderError("credential rejected by this endpoint")
                    if r.status_code != 200:
                        body = (await r.aread()).decode("utf-8", "replace")
                        raise ProviderError(f"HTTP {r.status_code}: {body[:300]}")
                    async for line in r.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        chunk = line[5:].strip()
                        if not chunk:
                            continue
                        try:
                            yield json.loads(chunk)
                        except json.JSONDecodeError as exc:
                            raise ProviderError("malformed SSE line from this endpoint") from exc
        except httpx.HTTPError as exc:
            # A refused or dropped connection is a provider failure the turn has to be
            # able to name, like every other failure here -- not an exception that ends
            # the reply in silence. Class name only: no URL, no key, into an event.
            raise ProviderError(
                f"request to this endpoint failed: {exc.__class__.__name__}") from exc

    # -- generation -----------------------------------------------------------
    def generate(self, messages: list[dict], *, model: str | None = None,
                 settings: dict | None = None,
                 tools: list[dict] | None = None):
        async def _gen() -> None:
            chosen = model or self.model_id
            if not chosen:
                raise ProviderError("no model selected for this provider configuration")
            system_text, chat = self._messages(messages)
            if not chat:
                raise ProviderError("this conversation has no user or assistant turn to send")
            s = settings or {}
            payload: dict = {"model": chosen, "messages": chat, "stream": True}
            max_tokens = s.get("max_tokens")
            # max_tokens is required by the reference, so it is always in the body
            payload["max_tokens"] = int(max_tokens) if max_tokens else DEFAULT_MAX_TOKENS
            if system_text:
                payload["system"] = system_text
            if s.get("stop_sequences"):
                payload["stop_sequences"] = s["stop_sequences"]
            for key in ("temperature", "top_p", "top_k"):
                if s.get(key) is not None:
                    log.info("%s is not sent to Anthropic: API version %s removed it "
                             "and answers 400 for every model", key, ANTHROPIC_VERSION)
            if tools and LLMCap.TOOLS in self.capabilities:
                declared = self._tools(tools)
                if declared:
                    payload["tools"] = declared
            tool_blocks: dict[int, dict] = {}
            finish: str | None = None
            async for ev in self._stream(payload, CHAT_TIMEOUT):
                kind = ev.get("type")
                if kind == "content_block_start":
                    block = ev.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        tool_blocks[ev.get("index", 0)] = {
                            "name": str(block.get("name") or ""),
                            "json": "",
                            "input": block.get("input") or {},
                        }
                elif kind == "content_block_delta":
                    delta = ev.get("delta") or {}
                    if delta.get("type") == "text_delta":
                        if text := delta.get("text"):
                            yield {"text": text}
                    elif delta.get("type") == "input_json_delta":
                        # accumulate the partial JSON per content-block index; it is
                        # parsed once, at content_block_stop
                        slot = tool_blocks.setdefault(
                            ev.get("index", 0), {"name": "", "json": "", "input": {}})
                        slot["json"] += delta.get("partial_json") or ""
                elif kind == "content_block_stop":
                    slot = tool_blocks.pop(ev.get("index", 0), None)
                    if slot and slot["name"]:
                        if slot["json"]:
                            try:
                                args = json.loads(slot["json"])
                            except json.JSONDecodeError:
                                args = {}
                        else:
                            # some blocks arrive whole, with input already filled in
                            args = slot["input"] if isinstance(slot["input"], dict) else {}
                        yield {"tool_call": {"name": slot["name"],
                                             "arguments": args if isinstance(args, dict) else {}}}
                elif kind == "message_delta":
                    if stop := (ev.get("delta") or {}).get("stop_reason"):
                        finish = _FINISH_REASON.get(str(stop), str(stop))
                elif kind == "error":
                    err = ev.get("error") or {}
                    raise ProviderError(
                        f"in-stream error from this endpoint: {err.get('type') or 'error'}: "
                        f"{str(err.get('message') or '')[:200]}")
                # message_start, ping, message_stop and the block types this voice
                # assistant does not use (thinking, citations, server tools) are read
                # and passed over; nothing here claims to render them
            yield {"done": True, "finish_reason": finish or "stop"}
        return _gen()

    # -- health ---------------------------------------------------------------
    async def test(self) -> HealthReport:
        detail = []
        if not self.api_key:
            return HealthReport(ok=False, detail="no API key configured for this provider")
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
        detail.append(f"sampling dials (temperature/top_p) are not sent: API version "
                      f"{ANTHROPIC_VERSION} removed them and answers 400 for them")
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
