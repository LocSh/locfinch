"""Home Assistant tools offered to tool-capable LLMs (Phase 7).

Honest scope: only the allowlisted domains appear in the tool schemas' enums and
are executable; a model asking for anything else gets a denial *as a tool result*
(no exception, no silent success). Tool availability is gated on the model's own
reported capabilities (Ollama /api/show), never assumed from its name.
"""
from __future__ import annotations

import re

from .ha import HAError, HAClient

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
ENTITY_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}(\.[a-zA-Z0-9_-]{1,100})?$")
_MAX_LIST = 60

DESCRIBE = (
    "Home Assistant tools. Use ha_list_entities/ha_get_state before acting when "
    "you are unsure which entity the user means; use ha_call_service to change things."
)


def schemas(allowed_domains: list[str], allowed_entities: list[str] | None = None,
            confirm_entities: list[str] | None = None) -> list[dict]:
    dom = {"type": "string", "enum": allowed_domains}
    call_desc = ("Call an HA service, e.g. domain=light service=turn_on entity_id=light.desk. "
                 "Services: turn_on/turn_off/toggle for lights/switches; set_temperature for climate.")
    if allowed_entities:
        call_desc += (" RESTRICTED: this assistant may only change these entities: "
                      + ", ".join(allowed_entities) + ". entity_id is required.")
    if confirm_entities:
        call_desc += (" CONFIRMATION POLICY: changes to these entities need the user's explicit "
                      "approval: " + ", ".join(confirm_entities) + ". If a call returns "
                      "'confirmation required', the action did NOT happen — tell the user to approve "
                      "or deny it on screen and never claim it was done.")
    return [
        {"type": "function", "function": {
            "name": "ha_list_entities",
            "description": "List Home Assistant entities (optionally one domain). " + DESCRIBE,
            "parameters": {"type": "object",
                           "properties": {"domain": dom},
                           "required": []}}},
        {"type": "function", "function": {
            "name": "ha_get_state",
            "description": "Get the current state of one HA entity (entity_id like 'light.desk').",
            "parameters": {"type": "object",
                           "properties": {"entity_id": {"type": "string"}},
                           "required": ["entity_id"]}}},
        {"type": "function", "function": {
            "name": "ha_call_service",
            "description": call_desc,
            "parameters": {"type": "object",
                           "properties": {"domain": dom,
                                          "service": {"type": "string"},
                                          "entity_id": {"type": "string"}},
                           "required": ["domain", "service"]}}},
    ]


def _denied(msg: str) -> str:
    return f"denied: {msg}"


def _entity_allowed(eid: str, patterns: list[str]) -> bool:
    """Exact entity_id, or a domain / 'domain.*' prefix pattern."""
    for p in patterns:
        base = p[:-2] if p.endswith(".*") else p
        if "." not in base:  # domain-scoped pattern: light or light.*
            if eid.startswith(base + "."):
                return True
        elif eid == p:
            return True
    return False


def needs_confirm(name: str, args: dict, confirm_patterns: list[str]) -> bool:
    """True when a tool call is a service call targeting an entity that matches this
    profile's confirm_entities patterns (same syntax as allowed_entities)."""
    if name != "ha_call_service" or not confirm_patterns:
        return False
    eid = args.get("entity_id")
    return isinstance(eid, str) and bool(eid) and _entity_allowed(eid, confirm_patterns)


async def execute(ha: HAClient, allowed: list[str], name: str, args: dict,
                  allowed_entities: list[str] | None = None) -> str:
    """Run a tool call, returning a short text result for the model. Never raises.

    allowed_entities (per-profile, snapshotted on the session) narrows ACTIONS:
    empty/None = every entity in the allowlisted domains; non-empty = only these
    entity_ids/domain globs, and ha_call_service must target one explicitly
    (a targetless service call would act on everything, so it is refused).
    READS (list/get state) stay domain-scoped — the model needs them to discover
    what it may act on; nothing is changed by a read.
    """
    try:
        if name == "ha_list_entities":
            domain = str(args.get("domain", "") or "")
            if domain and (not _NAME_RE.match(domain) or domain not in allowed):
                return _denied(f"domain {domain!r} not allowlisted")
            states = await ha.get_states()
            lines = []
            for s in states:
                eid = str(s.get("entity_id", ""))
                d = eid.split(".", 1)[0]
                if d not in allowed or (domain and d != domain):
                    continue
                attrs = s.get("attributes") or {}
                lines.append(f"{eid} = {s.get('state')} ({attrs.get('friendly_name', eid)})")
                if len(lines) >= _MAX_LIST:
                    lines.append(f"(truncated at {_MAX_LIST})")
                    break
            return "\n".join(lines) or "no entities found"

        if name == "ha_get_state":
            eid = str(args.get("entity_id", ""))
            if not ENTITY_RE.match(eid) or eid.split(".", 1)[0] not in allowed:
                return _denied(f"entity_id {eid!r} invalid or not allowlisted")
            states = await ha.get_states()
            for s in states:
                if s.get("entity_id") == eid:
                    return f"{eid} = {s.get('state')}"
            return "entity not found"

        if name == "ha_call_service":
            domain = str(args.get("domain", ""))
            service = str(args.get("service", ""))
            if not _NAME_RE.match(domain) or not _NAME_RE.match(service):
                return _denied("domain/service must be lowercase [a-z0-9_]")
            if domain not in allowed:
                return _denied(f"domain {domain!r} not in allowlist {','.join(allowed)}")
            data: dict = {}
            eid = args.get("entity_id")
            if isinstance(eid, str) and eid:
                if not ENTITY_RE.match(eid) or eid.split(".", 1)[0] not in allowed:
                    return _denied(f"entity_id {eid!r} invalid or not allowlisted")
                if allowed_entities and not _entity_allowed(eid, allowed_entities):
                    return _denied(f"entity {eid!r} is not in this profile's allowed entities "
                                   f"({','.join(allowed_entities)})")
                data["entity_id"] = eid
            elif allowed_entities:
                return _denied("this profile requires an explicit entity_id from its allowed "
                               f"entities ({','.join(allowed_entities)}); a service call without "
                               "a target would change everything")
            if isinstance(args.get("data"), dict):
                data.update(args["data"])
            changed = await ha.call_service(domain, service, data)
            target = f" on {eid}" if data.get("entity_id") else ""
            return f"called {domain}.{service}{target}; {len(changed)} entity state(s) reported back"

        return _denied(f"unknown tool {name!r}")
    except HAError as exc:
        return f"home assistant error: {exc.detail}"
    except Exception as exc:  # tool execution must never break a turn
        return f"tool execution failed: {exc.__class__.__name__}"
