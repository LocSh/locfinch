"""One tool-call shape between every LLM adapter and the turn (ADR-096).

Why this file exists. ``core.ha_tools.normalize`` is the only place untrusted tool
arguments are read, and ``core.orchestrator`` is the only place a call is executed.
Both spoke exactly **one** shape — Ollama's native one:

    {"id": ..., "function": {"name": ..., "arguments": {...}}}

while the adapters produced whatever their own wire format handed them. Ollama
matched; the OpenAI-compatible adapter (``providers/llm/openai_compat.py``) and the
Anthropic adapter (``providers/llm/anthropic.py``) each yielded the flat
``{"name": ..., "arguments": {...}}`` their servers' deltas naturally collapse to.
The orchestrator then read ``tc.get("function") or {}``, found nothing, and passed an
empty name to the guard: every Home Assistant command through those providers came
back as ``denied: unknown tool ''``. Nothing crashed, so nothing looked broken — the
model simply reported that the tool did not exist.

This module is the seam. An adapter's job is to translate its wire format into the
canonical shape on the way in; the turn's job is to read exactly that shape; and the
history each adapter gets back is also canonical, so each adapter translates it into
its own wire format on the way out (which is what OpenAI-compatible servers insist
on: an ``id`` per call and ``arguments`` as a JSON **string**, and what Anthropic
insists on: ``tool_use``/``tool_result`` blocks paired by id).

Honesty notes:
- ``parse_arguments`` never guesses at broken JSON. Truncated or non-object argument
  text becomes ``{}``, which the guard refuses with a message the model is told,
  rather than executing a call nobody described.
- ``normalize_call`` is deliberately tolerant of the flat and wrapped shapes both.
  That is not decoration: the shape mismatch was silent, so the reader accepts what
  the old adapters emitted, and the tests pin that a mis-shaped call still reaches
  the guard instead of vanishing into ``unknown tool ''``.
- A call id is carried when the provider supplied one. When it did not (older
  Ollama, a server that omits it), no id is invented here: the adapters that need
  one for a follow-up request generate it in their own wire shape, where the
  requirement lives.
"""
from __future__ import annotations

import json

#: The keys the canonical shape uses. Not exported for the UI — this is the contract
#: between an adapter and the turn, and nothing else in the product reads it.
CALL_KEYS = ("function", "id")


def parse_arguments(raw) -> dict:
    """Model-supplied arguments, always a dict. Broken input is an empty dict.

    Adapters hand this different things: Ollama an object, an OpenAI-compatible
    stream a JSON string accumulated across deltas, Anthropic the accumulated
    ``partial_json``. A model that streams half an object (or an endpoint that
    returns ``null``) gets ``{}`` — the guard then refuses the call for a reason the
    model can read and correct, which is what ADR-069 is for.
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def normalize_call(raw) -> dict:
    """Any provider's tool call -> the canonical turn shape.

    Accepts the wrapped (``{"function": {...}}``), the flat (``{"name", "arguments"}``)
    and the Anthropic-ish (``{"name", "input"}``) spellings, with the id under any of
    the names providers actually use on the wire.
    """
    if not isinstance(raw, dict):
        return {"function": {"name": "", "arguments": {}}}
    fn = raw.get("function") if isinstance(raw.get("function"), dict) else {}
    name = str(fn.get("name") or raw.get("name") or raw.get("tool_name") or "")
    if "arguments" in fn:
        raw_args = fn.get("arguments")
    elif "arguments" in raw:
        raw_args = raw.get("arguments")
    else:
        raw_args = raw.get("input")
    call_id = ""
    for key in ("id", "tool_use_id", "call_id", "tool_call_id"):
        value = raw.get(key) or fn.get(key)
        if value:
            call_id = str(value)
            break
    out: dict = {"function": {"name": name, "arguments": parse_arguments(raw_args)}}
    if call_id:
        out["id"] = call_id
    if raw.get("type"):  # OpenAI-compat calls carry type: "function"; keep it visible
        out["type"] = str(raw["type"])
    return out


def call_name(raw) -> str:
    """The tool name of a call, from either spelling."""
    return str(normalize_call(raw)["function"]["name"])


def call_arguments(raw) -> dict:
    """The arguments of a call, from either spelling, always a dict."""
    return normalize_call(raw)["function"]["arguments"]


def call_id(raw) -> str:
    """The provider's call id, or "" when the provider did not give one."""
    return str(normalize_call(raw).get("id", ""))


def assistant_turn(calls, *, content: str = "") -> dict:
    """The assistant history entry for a round of tool calls, in canonical shape.

    This is the shape the engine stores and replays; each adapter converts it to its
    own wire shape. It is identical to what the engine stored before this seam
    existed, which is why the working Ollama path did not have to change.
    """
    turn: dict = {"role": "assistant", "content": content,
                  "tool_calls": [normalize_call(c) for c in calls]}
    return turn


def tool_turn(name: str, content: str, *, id_: str = "") -> dict:
    """The engine's result turn for one executed call.

    ``id_`` is what lets an adapter answer with a native ``tool_result``/``tool``
    message instead of paraphrasing the result as user text. Empty means the
    provider never gave an id, and the adapter says so in the way its API allows.
    """
    turn = {"role": "tool", "tool_name": name, "content": content}
    if id_:
        turn["tool_call_id"] = id_
    return turn


def openai_wire_call(call: dict, *, fallback_id: str = "") -> dict:
    """Canonical call -> the strict OpenAI chat-completions ``tool_calls`` entry.

    The interface this adapter speaks wants ``id``, ``type: "function"`` and
    ``arguments`` as a JSON *string*. A call that arrived without an id gets
    ``fallback_id`` (the caller numbers them per request), because a missing id makes
    the matching ``role: tool`` turn impossible and the follow-up request invalid.
    """
    call = normalize_call(call)
    fn = call["function"]
    out: dict = {"type": "function",
                 "function": {"name": fn["name"],
                              "arguments": json.dumps(fn["arguments"])}}
    out["id"] = call.get("id") or fallback_id
    return out
