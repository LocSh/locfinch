"""Home Assistant tools offered to tool-capable LLMs (Phase 7).

Honest scope: only the allowlisted domains appear in the tool schemas' enums and
are executable; a model asking for anything else gets a denial *as a tool result*
(no exception, no silent success). Tool availability is gated on the model's own
reported capabilities (Ollama /api/show), never assumed from its name.

Why this file normalizes before it decides (ADR-069)
--------------------------------------------------------------
An earlier version validated ``entity_id`` and then merged whatever else the model
had put in ``data`` straight into the payload sent to Home Assistant. HA reads its
*target* from that same payload (``entity_id``, ``device_id``, ``area_id``), so a
call could present a permitted entity, pass the check, and then act on a different
entity — or on a device or area the profile's allowlist has no way to speak about.
``needs_confirm`` had the same root flaw: it looked at ``args["entity_id"]`` while
execution later used the merged payload, so the thing the user approved was not the
thing that ran. Both come from deciding and executing from two different readings of
untrusted input.

The rule now, in one sentence: **one normalized Action per call, and everything
downstream — the confirmation decision, what the user is shown, and the payload that
is executed — is derived from that one object.**

* :func:`normalize` is the only reader of model-supplied arguments. It whitelists the
  argument names each tool accepts, validates every entity target, refuses HA's other
  target fields outright, and sanitizes ``data`` to flat service parameters. A target
  smuggled inside ``data`` is a *refusal*, never a merge.
* :func:`needs_confirm` and :meth:`Action.describe` are computed from that Action, and
  the Action's :meth:`Action.fingerprint` is stored with the pending confirmation so
  an approval is bound to one exact action.
* :func:`execute` can only send what an Action already holds, and
  :func:`revalidate` re-applies the rules in force at approval time (an admin may have
  tightened the allowlist while a confirmation sat pending).
* Nothing here logs parameter *values*: the audit line names the action, its targets
  and the parameter keys, because service data can carry anything a user typed.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field, replace

from .ha import HAError, HAClient

log = logging.getLogger("locfinch.ha_tools")

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
ENTITY_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}(\.[a-zA-Z0-9_-]{1,100})?$")
_DATA_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_MAX_LIST = 60
_MAX_TARGETS = 12
_MAX_DATA_KEYS = 24
_MAX_DATA_CHARS = 1200
_MAX_STR = 400
_MAX_LIST_ITEMS = 40

# HA's own target fields. Only entity_id is authorized here: a profile's allowlist is
# written in entities, so a device_id or area_id names something no rule in the system
# can authorize — it is refused, not guessed at.
_TARGET_KEYS = ("entity_id", "device_id", "area_id")

TOOL_NAMES = ("ha_list_entities", "ha_get_state", "ha_call_service")
_ALLOWED_ARGS = {"ha_list_entities": {"domain"},
                 "ha_get_state": {"entity_id"},
                 "ha_call_service": {"domain", "service", "entity_id", "data"}}

DESCRIBE = (
    "Home Assistant tools. Use ha_list_entities/ha_get_state before acting when "
    "you are unsure which entity the user means; use ha_call_service to change things."
)


def schemas(allowed_domains: list[str], allowed_entities: list[str] | None = None,
            confirm_entities: list[str] | None = None) -> list[dict]:
    dom = {"type": "string", "enum": allowed_domains}
    call_desc = ("Call an HA service, e.g. domain=light service=turn_on entity_id=light.desk. "
                 "Services: turn_on/turn_off/toggle for lights/switches; set_temperature for climate. "
                 "The entity to change goes in entity_id and nowhere else — a service parameter "
                 "that names a target (entity_id, device_id, area_id) is rejected.")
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
                           "required": [], "additionalProperties": False}}},
        {"type": "function", "function": {
            "name": "ha_get_state",
            "description": "Get the current state of one HA entity (entity_id like 'light.desk').",
            "parameters": {"type": "object",
                           "properties": {"entity_id": {"type": "string"}},
                           "required": ["entity_id"], "additionalProperties": False}}},
        {"type": "function", "function": {
            "name": "ha_call_service",
            "description": call_desc,
            "parameters": {"type": "object",
                           "properties": {"domain": dom,
                                          "service": {"type": "string"},
                                          "entity_id": {"type": "string",
                                                        "description": "the entity (or a list of "
                                                                       "entities) this call changes"},
                                          "data": {"type": "object",
                                                   "description": "service parameters only (e.g. "
                                                                  "brightness, color_temp_kelvin); "
                                                                  "never a target"}},
                           "required": ["domain", "service"], "additionalProperties": False}}},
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


def _pattern_domain(pattern: str) -> str:
    """The domain a pattern speaks about: 'light', 'light.*' and 'light.desk' -> 'light'."""
    return pattern.split(".", 1)[0]


@dataclass(frozen=True)
class Action:
    """One HA call, fully validated — the only thing the rest of this module accepts.

    ``problem`` is non-empty when the call was refused; the Action then carries no
    targets and no data, so it cannot be executed even by accident.
    """

    name: str
    domain: str = ""
    service: str = ""
    entity_ids: tuple[str, ...] = ()
    data: dict = field(default_factory=dict)
    # The domains a READ may see. normalize fills it from the allowlist in force when
    # the call was made; revalidate rebuilds it from the rules in force now, so stored
    # state can never widen what a read is allowed to return.
    domains: tuple[str, ...] = ()
    problem: str = ""

    @property
    def ok(self) -> bool:
        return not self.problem

    def args_view(self) -> dict:
        """The call as shown to the user and to the event stream: normalized, so what
        is displayed is what will run (single targets stay a plain string)."""
        out: dict = {"domain": self.domain, "service": self.service}
        if self.entity_ids:
            out["entity_id"] = (list(self.entity_ids)
                                if len(self.entity_ids) > 1 else self.entity_ids[0])
        if self.data:
            out["data"] = dict(self.data)
        return out

    def describe(self) -> str:
        """Human-readable summary for the approval card: what runs, on what.

        For a refused Action this says so, rather than describing a call that will
        never happen — the event stream shows this text to the Inspector.
        """
        if not self.ok:
            return f"{self.name}: refused — {self.problem}"
        tgt = ", ".join(self.entity_ids) if self.entity_ids else "every entity in the domain"
        params = ", ".join(sorted(self.data)) if self.data else "no parameters"
        return f"{self.domain}.{self.service} on {tgt} ({params})"

    def fingerprint(self) -> str:
        """Stable hash of the exact action, so an approval is bound to one payload."""
        canon = json.dumps({"name": self.name, "domain": self.domain, "service": self.service,
                            "entity_ids": list(self.entity_ids), "data": self.data},
                           sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {"name": self.name, "domain": self.domain, "service": self.service,
                "entity_ids": list(self.entity_ids), "data": dict(self.data),
                "domains": list(self.domains), "problem": self.problem}

    @classmethod
    def from_dict(cls, stored: dict) -> "Action":
        eids = stored.get("entity_ids") or []
        data = stored.get("data") or {}
        return cls(name=str(stored.get("name", "")), domain=str(stored.get("domain", "")),
                   service=str(stored.get("service", "")),
                   entity_ids=tuple(str(e) for e in eids),
                   data=dict(data) if isinstance(data, dict) else {},
                   domains=tuple(str(d) for d in (stored.get("domains") or [])),
                   problem=str(stored.get("problem", "")))


def _targets(args: dict) -> tuple[tuple[str, ...], str]:
    """Read entity_id (a string or a list of strings) into a de-duplicated tuple."""
    raw = args.get("entity_id")
    if raw is None or raw == "":
        return (), ""
    items = raw if isinstance(raw, list) else [raw]
    if len(items) > _MAX_TARGETS:
        return (), f"too many entity_id values (max {_MAX_TARGETS})"
    out: list[str] = []
    for item in items:
        if not isinstance(item, str) or not ENTITY_RE.match(item):
            return (), f"entity_id {item!r} is not a valid entity id"
        if item not in out:
            out.append(item)
    return tuple(out), ""


def _plain_value(value) -> tuple[bool, str]:
    if value is None or isinstance(value, bool):
        return True, ""
    if isinstance(value, (int, float)):
        return True, ""
    if isinstance(value, str):
        return (len(value) <= _MAX_STR, f"value must be {_MAX_STR} characters or fewer")
    if isinstance(value, list):
        if len(value) > _MAX_LIST_ITEMS:
            return False, f"list must have {_MAX_LIST_ITEMS} items or fewer"
        for item in value:
            if isinstance(item, bool) or isinstance(item, (int, float)):
                continue
            if isinstance(item, str) and len(item) <= _MAX_STR:
                continue
            return False, "lists may only hold strings, numbers or booleans"
        return True, ""
    return False, "value must be a string, number, boolean, null or a flat list of them"


def _clean_data(args: dict) -> tuple[dict, str]:
    """Service parameters, sanitized. A target hidden in data is a refusal, not a merge."""
    raw = args.get("data")
    if raw is None or raw == {}:
        return {}, ""
    if not isinstance(raw, dict):
        return {}, "data must be an object of service parameters"
    if len(raw) > _MAX_DATA_KEYS:
        return {}, f"data has too many keys (max {_MAX_DATA_KEYS})"
    out: dict = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not _DATA_KEY_RE.match(key):
            return {}, f"data key {key!r} is not a service parameter name"
        if key in _TARGET_KEYS:
            return {}, (f"data.{key} names a target, and targets may only be given as the "
                        "top-level entity_id — that is the thing this profile's permissions "
                        "are written in")
        ok, why = _plain_value(value)
        if not ok:
            return {}, f"data.{key}: {why}"
        out[key] = value
    if len(json.dumps(out, separators=(",", ":"))) > _MAX_DATA_CHARS:
        return {}, f"data is too large (max {_MAX_DATA_CHARS} characters)"
    return out, ""


def _data_is_clean(data: dict) -> str:
    """Last-line check that stored/sanitized data still carries no target keys.

    normalize refuses these up front; this exists so that even a hand-built or
    corrupted Action cannot smuggle a target past the last step before HA sees it.
    """
    for key in data:
        if str(key) in _TARGET_KEYS:
            return (f"data.{key} names a target, and targets may only be given as the "
                    "top-level entity_id")
    return ""


def _unexpected(name: str, args: dict) -> str:
    extra = sorted(str(k) for k in args if k not in _ALLOWED_ARGS[name])
    if not extra:
        return ""
    return (f"unexpected argument(s) {', '.join(extra)}; "
            f"{name} accepts only: {', '.join(sorted(_ALLOWED_ARGS[name]))}")


def normalize(name: str, args: dict, allowed_domains: list[str],
              allowed_entities: list[str] | None = None) -> Action:
    """Turn model-supplied tool arguments into one validated Action (or a refusal).

    This is the only place untrusted tool arguments are read. Refusals carry a message
    the model is told, so it can correct itself instead of silently doing something else.
    """
    if not isinstance(args, dict):
        args = {}
    if name not in TOOL_NAMES:
        return Action(name=name, problem=f"unknown tool {name!r}")
    extra = _unexpected(name, args)
    if extra:
        return Action(name=name, problem=extra)

    if name == "ha_list_entities":
        domain = str(args.get("domain", "") or "")
        if domain and (not _NAME_RE.match(domain) or domain not in allowed_domains):
            return Action(name=name, domain=domain,
                          problem=f"domain {domain!r} not allowlisted")
        return Action(name=name, domain=domain,
                      domains=(domain,) if domain else tuple(allowed_domains))

    if name == "ha_get_state":
        eids, why = _targets(args)
        if why:
            return Action(name=name, problem=why)
        if not eids:
            return Action(name=name, problem="entity_id is required")
        eid = eids[0]
        if eid.split(".", 1)[0] not in allowed_domains:
            return Action(name=name, problem=f"entity_id {eid!r} invalid or not allowlisted")
        return Action(name=name, domain=eid.split(".", 1)[0], entity_ids=(eid,),
                      domains=(eid.split(".", 1)[0],))

    # ha_call_service
    domain = str(args.get("domain", ""))
    service = str(args.get("service", ""))
    if not _NAME_RE.match(domain) or not _NAME_RE.match(service):
        return Action(name=name, domain=domain, service=service,
                      problem="domain/service must be lowercase [a-z0-9_]")
    if domain not in allowed_domains:
        return Action(name=name, domain=domain, service=service,
                      problem=f"domain {domain!r} not in allowlist {','.join(allowed_domains)}")
    eids, why = _targets(args)
    if why:
        return Action(name=name, domain=domain, service=service, problem=why)
    data, why = _clean_data(args)
    if why:
        return Action(name=name, domain=domain, service=service, problem=why)
    for eid in eids:
        if eid.split(".", 1)[0] not in allowed_domains:
            return Action(name=name, domain=domain, service=service,
                          problem=f"entity_id {eid!r} invalid or not allowlisted")
        if allowed_entities and not _entity_allowed(eid, allowed_entities):
            return Action(name=name, domain=domain, service=service,
                          problem=f"entity {eid!r} is not in this profile's allowed entities "
                                  f"({','.join(allowed_entities)})")
    if allowed_entities and not eids:
        return Action(name=name, domain=domain, service=service,
                      problem="this profile requires an explicit entity_id from its allowed "
                              f"entities ({','.join(allowed_entities)}); a service call without "
                              "a target would change everything")
    return Action(name=name, domain=domain, service=service, entity_ids=eids, data=data,
                  domains=(domain,))


def needs_confirm(action: Action, confirm_patterns: list[str]) -> bool:
    """True when the user must approve this action before anything runs.

    Computed from the SAME normalized Action that would be executed, so the approval
    the user is offered cannot be about a different target than the one that runs. A
    call with no explicit target is confirm-worthy whenever a confirm pattern names
    anything in that domain — an untargeted light.turn_on does change the protected
    lights, so it must not slip past the gate by omitting entity_id.
    """
    if action.name != "ha_call_service" or not confirm_patterns or not action.ok:
        return False
    if action.entity_ids:
        return any(_entity_allowed(e, confirm_patterns) for e in action.entity_ids)
    return any(_pattern_domain(p) == action.domain for p in confirm_patterns)


def revalidate(action: Action, allowed_domains: list[str],
               allowed_entities: list[str] | None) -> tuple[Action, str]:
    """Re-check a stored action against the rules in force *now*.

    Returns ``(action_that_may_run, problem)`` — problem is "" when it may run. An
    approval can arrive minutes after the model asked, and the operator may have
    narrowed LF_HA_ALLOWED_DOMAINS or the profile's entities in between, so the rules
    at approval time win, not the ones at request time. The read scope is rebuilt here
    for the same reason: whatever a stored action claims it may read is ignored.
    """
    if not action.ok:
        return action, action.problem
    if action.name not in TOOL_NAMES:
        return action, f"unknown tool {action.name!r}"
    if action.domain and action.domain not in allowed_domains:
        return action, f"domain {action.domain!r} not in allowlist {','.join(allowed_domains)}"
    if action.name == "ha_list_entities":
        scope = tuple(d for d in action.domains if d in allowed_domains)
        if action.domain and action.domain not in allowed_domains:
            return action, f"domain {action.domain!r} not allowlisted"
        return replace(action, domains=scope or tuple(allowed_domains)), ""
    if action.name == "ha_get_state":
        if not action.entity_ids or not ENTITY_RE.match(action.entity_ids[0]):
            return action, "entity_id is required"
        d = action.entity_ids[0].split(".", 1)[0]
        if d not in allowed_domains:
            return action, f"entity_id {action.entity_ids[0]!r} invalid or not allowlisted"
        return replace(action, domain=d, domains=(d,)), ""
    # ha_call_service
    if not _NAME_RE.match(action.domain) or not _NAME_RE.match(action.service):
        return action, "domain/service must be lowercase [a-z0-9_]"
    problem = _data_is_clean(action.data)
    if problem:
        return action, problem
    for eid in action.entity_ids:
        if not ENTITY_RE.match(eid) or eid.split(".", 1)[0] not in allowed_domains:
            return action, f"entity_id {eid!r} invalid or not allowlisted"
        if allowed_entities and not _entity_allowed(eid, allowed_entities):
            return action, (f"entity {eid!r} is not in this profile's allowed entities "
                            f"({','.join(allowed_entities)})")
    if allowed_entities and not action.entity_ids:
        return action, ("this profile requires an explicit entity_id from its allowed entities "
                        f"({','.join(allowed_entities)}); a service call without a target would "
                        "change everything")
    return replace(action, domains=(action.domain,)), ""


async def execute(ha: HAClient, action: Action) -> str:
    """Run a normalized Action, returning a short text result for the model. Never raises.

    ``execute`` no longer sees raw arguments: the only things it can put on the wire
    are the domain, service, validated targets and sanitized parameters already inside
    the Action, so there is no post-validation merge left to attack.
    """
    try:
        if not action.ok:
            log.warning("ha tool denied: %s — %s", action.name, action.problem)
            return _denied(action.problem)

        if action.name == "ha_list_entities":
            domain = action.domain
            states = await ha.get_states()
            lines = []
            for s in states:
                eid = str(s.get("entity_id", ""))
                d = eid.split(".", 1)[0]
                # read scope comes from the Action, which normalize built from the
                # allowlist in force when the call was made — never from the model
                if d not in action.domains or (domain and d != domain):
                    continue
                attrs = s.get("attributes") or {}
                lines.append(f"{eid} = {s.get('state')} ({attrs.get('friendly_name', eid)})")
                if len(lines) >= _MAX_LIST:
                    lines.append(f"(truncated at {_MAX_LIST})")
                    break
            log.info("ha tool allowed: ha_list_entities domain=%s -> %d line(s)", domain or "*", len(lines))
            return "\n".join(lines) or "no entities found"

        if action.name == "ha_get_state":
            eid = action.entity_ids[0]
            states = await ha.get_states()
            for s in states:
                if s.get("entity_id") == eid:
                    log.info("ha tool allowed: ha_get_state %s", eid)
                    return f"{eid} = {s.get('state')}"
            return "entity not found"

        # ha_call_service
        smuggled = _data_is_clean(action.data)
        if smuggled:
            log.warning("ha tool denied: %s — %s", action.name, smuggled)
            return _denied(smuggled)
        payload: dict = dict(action.data)
        if len(action.entity_ids) > 1:
            payload["entity_id"] = list(action.entity_ids)
        elif action.entity_ids:
            payload["entity_id"] = action.entity_ids[0]
        ids = list(action.entity_ids)
        before = await ha.read_before(ids)
        echoed = await ha.call_service(action.domain, action.service, payload)
        # What Home Assistant echoed back is not the outcome. On a real instance the
        # service-call reply is often an empty list even when the device changed
        # (ADR-093), so the number the model hears comes from reading the target back.
        observed = await ha.read_back(ids)
        # "now" only when the state differs from the one snapshotted before the call;
        # a command that changed nothing is reported as changing nothing.
        parts = [f'{eid} is {"still" if before.get(eid) == st else "now"} "{st}"'
                 for eid, st in observed.items()]
        seen = "; ".join(parts)
        # Audit line: action, targets, parameter KEYS only (values can be anything the
        # user ever said), and the outcome we can actually evidence. No token, no payload dump.
        log.info("ha tool allowed: %s targets=%s params=%s -> %s",
                 f"{action.domain}.{action.service}",
                 ",".join(ids) or "(domain-wide)",
                 ",".join(sorted(action.data)) or "-",
                 seen or f"state not readable back (HA echoed {len(echoed)} entity state(s))")
        target = f" on {','.join(ids)}" if ids else ""
        if observed:
            return f"called {action.domain}.{action.service}{target}; {seen}"
        if ids:
            return (f"called {action.domain}.{action.service}{target}; Home Assistant accepted the call "
                    "but the target's new state could not be read back — say the command was sent, "
                    "not that the device changed")
        return (f"called {action.domain}.{action.service} with no entity named; "
                f"Home Assistant reported {len(echoed)} entity state(s) back and there was no target "
                "to verify against")

    except HAError as exc:
        log.warning("ha tool failed: %s — %s", action.name, exc.detail)
        return f"home assistant error: {exc.detail}"
    except Exception as exc:  # tool execution must never break a turn
        log.warning("ha tool crashed: %s — %s", action.name, exc.__class__.__name__)
        return f"tool execution failed: {exc.__class__.__name__}"
