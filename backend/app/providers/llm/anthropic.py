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
  a ``tool_call`` is reported only when a ``tool_use`` content block really arrived,
  and ``model_capabilities()`` answers the orchestrator with the same declaration.
- The engine's tool round is the canonical one from ``providers/llm/toolcall.py``,
  which carries the provider's call id, so a round can go back as a native
  ``tool_use`` / ``tool_result`` pair — which is what this adapter does whenever
  every call in the round has a result to answer it. A round that has no result for
  each call (a history written before call ids were carried, or a turn that was cut
  short) still goes back the way it used to: the assistant turn is dropped and the
  result re-sent as an ordinary user line naming the tool. That is a real loss,
  stated rather than hidden, and it is only reached when there is nothing to pair on.
- Model listing reads only the fields the models page documents; ``supports_tools``
  stays ``None`` (unknown) because this adapter verifies tool use instead of
  trusting a capability field.
"""
from __future__ import annotations

import json
import logging

import httpx

from ..base import HealthReport, LLMCap, LLMProvider, ModelInfo
from ..failures import exception_label, provider_body
from ..llm.ollama import ProviderError
from .toolcall import call_name, normalize_call, parse_arguments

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
            raise ProviderError(
                f"model list failed ({exception_label(exc)})") from exc
        return out

    # -- request body ---------------------------------------------------------
    def _messages(self, messages: list[dict]) -> tuple[str, list[dict]]:
        """Split the engine's history into (system text, Anthropic messages).

        The reference keeps the system prompt out of ``messages``, in the top-level
        ``system`` field, and ``messages`` entries carry a user/assistant role. The
        docs also say consecutive user or assistant turns are combined into one turn,
        so the alternation is left to the API.

        A tool round is replayed the way this API asks for it: the assistant turn
        becomes ``tool_use`` blocks and each result becomes a ``tool_result`` block
        keyed to its call. A ``tool_use`` block cannot be sent without an ``id``, and
        a ``tool_result`` cannot be sent without the id it answers — so when the
        provider never gave one (the engine's shape allows for that), an id is minted
        for this request and used for both halves. That minted id is never shown to
        anyone as if Claude had sent it; it is plumbing inside one request.

        A round whose calls do not all have results cannot be expressed this way, and
        it goes back the way it always did here: the assistant turn is dropped and
        each result re-sent as a user line naming the tool.
        """
        system_parts: list[str] = []
        chat: list[dict] = []
        index = 0
        minted = 0
        while index < len(messages):
            m = messages[index]
            role = m.get("role")
            content = m.get("content") or ""
            if role == "system":
                if content:
                    system_parts.append(str(content))
                index += 1
            elif role == "assistant" and m.get("tool_calls"):
                calls = m["tool_calls"] or []
                following = index + 1
                results: list[dict] = []
                while following < len(messages) and messages[following].get("role") == "tool":
                    results.append(messages[following])
                    following += 1
                if calls and len(results) >= len(calls):
                    blocks: list[dict] = []
                    if content:
                        blocks.append({"type": "text", "text": str(content)})
                    ids: list[str] = []
                    for raw_call in calls:
                        call = normalize_call(raw_call)
                        minted += 1
                        call_id = str(call.get("id") or f"toolu_locfinch_{minted}")
                        ids.append(call_id)
                        blocks.append({"type": "tool_use", "id": call_id,
                                       "name": call["function"]["name"],
                                       "input": call["function"]["arguments"]})
                    chat.append({"role": "assistant", "content": blocks})
                    for res, call_id in zip(results, ids):
                        chat.append({"role": "user", "content": [
                            {"type": "tool_result", "tool_use_id": call_id,
                             "content": str(res.get("content") or "")}]})
                    index = following
                else:
                    # No id to hang this on: the documented fallback, in order.
                    for res in results:
                        chat.append({"role": "user",
                                     "content": f"Result of the {res.get('tool_name') or 'tool'} "
                                                f"call: {res.get('content') or ''}"})
                    index = following if results else index + 1
            elif role in ("user", "assistant"):
                chat.append({"role": role, "content": content})
                index += 1
            elif role == "tool":
                # a stray result turn with no assistant round before it: plain text,
                # because there is no tool_use block for it to answer
                chat.append({"role": "user",
                             "content": f"Result of the {m.get('tool_name') or 'tool'} "
                                        f"call: {content}"})
                index += 1
            else:
                index += 1
        return "\n\n".join(system_parts), chat

    async def model_capabilities(self, model: str) -> list[str]:
        """What this configuration may be asked to do, as ``core.orchestrator`` reads it.

        Home Assistant tools are offered only when this says ``"tools"``. Anthropic's
        models page does not carry a per-model tool capability the adapter could read
        (and ``supports_tools`` stays ``None`` above for the same reason), so the
        answer is the configuration's declaration — the one ``test()`` verifies by
        sending a real ``tool_use`` schema and reporting "tool calling verified" or
        "this call returned prose only" (ADR-005). A card that never declared tool
        calling gets no device tools, which is the safe direction.
        """
        return ["tools"] if LLMCap.TOOLS in self.capabilities else []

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
                        # provider_body: scrubbed, one line, capped. An error body is
                        # the one place a relay gets to write into a message a screen
                        # shows, and relays answer bad requests by quoting the request
                        # back — headers included.
                        body = provider_body((await r.aread()).decode("utf-8", "replace"))
                        raise ProviderError(f"HTTP {r.status_code}: {body}")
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
                            "id": str(block.get("id") or ""),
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
                            ev.get("index", 0),
                            {"id": "", "name": "", "json": "", "input": {}})
                        slot["json"] += delta.get("partial_json") or ""
                elif kind == "content_block_stop":
                    slot = tool_blocks.pop(ev.get("index", 0), None)
                    if slot and slot["name"]:
                        if slot["json"]:
                            args = parse_arguments(slot["json"])
                        else:
                            # some blocks arrive whole, with input already filled in
                            args = parse_arguments(slot["input"])
                        # The canonical call (toolcall.py), carrying the tool_use id so
                        # the follow-up request can answer for it. This used to be the
                        # flat {"name", "arguments"} pair, which the turn read as an
                        # empty tool name and the guard refused.
                        yield {"tool_call": normalize_call(
                            {"name": slot["name"], "arguments": args,
                             "id": slot["id"]})}
                elif kind == "message_delta":
                    if stop := (ev.get("delta") or {}).get("stop_reason"):
                        finish = _FINISH_REASON.get(str(stop), str(stop))
                elif kind == "error":
                    err = ev.get("error") or {}
                    raise ProviderError(
                        f"in-stream error from this endpoint: {err.get('type') or 'error'}: "
                        f"{provider_body(str(err.get('message') or ''), 200)}")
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
                        got = call_name(ev["tool_call"])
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
