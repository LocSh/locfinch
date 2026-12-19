"""Home Assistant admin routes (Phase 7).

Honesty notes: only non-secret facts leave this router — the HA token is never
in any response or log, including the settings routes, which report its length and
where it came from but never its value. Entity states come from the
WebSocket-pushed cache when the push link is live (source: "push"); otherwise they
are point-in-time REST reads (source: "rest"), and the response says which. Service
calls are restricted to the allowed-domain allowlist, which is now editable here as
well as in the environment (ADR-094); the response always says which source won.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from ..core import haconn
from ..core.ha import HAClient, HAError
from .auth import require_admin

log = logging.getLogger("locfinch.ha_admin")

router = APIRouter(prefix="/ha", tags=["home-assistant"], dependencies=[Depends(require_admin)])

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")  # HA domain/service names
_MAX_DATA_CHARS = 4000  # a service payload is small by nature; a bigger one is a bug or an attack


def _client(request: Request):
    ha = getattr(request.app.state, "ha", None)
    if ha is None:
        raise HTTPException(503, "Home Assistant integration is not configured — set the address and "
                                 "token on the Home & devices page, or LF_HA_URL / LF_HA_TOKEN in .env")
    ha.start_watch()  # idempotent: starts the state_changed subscriber on first use
    return ha


def _mapped(exc: HAError) -> HTTPException:
    if exc.status == 401:
        return HTTPException(502, exc.detail)
    if exc.status is None:
        return HTTPException(503, exc.detail)
    return HTTPException(502, exc.detail)


@router.get("")
async def ha_status(request: Request) -> dict:
    cfg = haconn.of(request.app.state)
    if not cfg.configured:
        return {"configured": False, **cfg.public(),
                "hint": "set the address and a long-lived access token on the Home & devices page, "
                        "or LF_HA_URL and LF_HA_TOKEN in .env"}
    out = dict(cfg.public())
    ha = getattr(request.app.state, "ha", None)
    if ha is not None:
        ha.start_watch()  # idempotent; status is usually the first route the UI hits
        out["push"] = {"connected": bool(ha.watch_connected), "since": ha.watch_since}
        try:
            info = await ha.ping()
            out["reachable"] = True
            out["api_message"] = info.get("message", "")
        except HAError as exc:
            out["reachable"] = False
            out["error"] = exc.detail
    return out


# ---- the connection itself: what the operator may set from the browser (ADR-094) ----

class HaSettingsPatch(BaseModel):
    url: str | None = Field(default=None, max_length=haconn.URL_MAX)
    token: str | None = None  # omitted or null = leave the stored token alone; "" clears it
    allowed_domains: list[str] | None = None

    @field_validator("allowed_domains")
    @classmethod
    def _bounded(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and len(v) > haconn.MAX_DOMAINS:
            raise ValueError(f"at most {haconn.MAX_DOMAINS} domains may be allowed")
        return v


def _settings_response(cfg: haconn.HAConn, **extra: Any) -> dict:
    return {**cfg.public(), **extra}


@router.get("/settings")
async def ha_get_settings(request: Request) -> dict:
    """The connection in force, with its source. Never the token value."""
    cfg = haconn.of(request.app.state)
    row = await haconn.read_row(request.app.state.db)
    out = _settings_response(cfg, saved=bool(row))
    if not cfg.configured:
        out["hint"] = ("No Home Assistant address is set in either place. Put the address here and "
                       "a long-lived access token (profile → Security → Long-lived access tokens), "
                       "or set LF_HA_URL / LF_HA_TOKEN in .env.")
    return out


@router.put("/settings")
async def ha_put_settings(request: Request, patch: HaSettingsPatch) -> dict:
    """Save the connection and make the running backend use it — no restart, no rebuild.

    A saved token is Fernet-encrypted into the settings row and is never echoed back.
    ``token`` is write-only: send a value to set one, send "" to drop the stored one and
    fall back to the environment, and omit it to leave it as it is.
    """
    st = request.app.state
    url, err = haconn.clean_url(patch.url or "")
    if err:
        raise HTTPException(422, f"address: {err}")
    domains: list[str] | None = None
    if patch.allowed_domains is not None:
        cleaned, derr = haconn.clean_domains(patch.allowed_domains)
        if derr:
            raise HTTPException(422, f"domains: {derr}")
        domains = list(cleaned)
    row = await haconn.read_row(st.db)
    token = patch.token.strip() if isinstance(patch.token, str) else None
    if token and len(token) > haconn.TOKEN_MAX:
        raise HTTPException(422, f"the token is longer than {haconn.TOKEN_MAX} characters, "
                                 "which is not a Home Assistant long-lived access token")
    await haconn.save(st.db, st.secrets, url=url, token=token, domains=domains,
                      current_enc=str(row.get("token_enc") or ""))
    st.ha_saved = await haconn.read_saved(st.db, st.secrets)
    live = haconn.of(st)
    await haconn.rewire(st, live)
    # Audit line: what changed and where it came from. Never the token, not even part of it.
    log.info("home assistant connection saved: url=%s (source %s) domains=%s (source %s) token=%s",
             live.url, live.url_source, ",".join(live.domains) or "(none)", live.domains_source,
             "unchanged" if token is None else ("cleared" if not token else f"saved ({len(token)} chars)"))
    return _settings_response(live, tested=False)


@router.delete("/settings")
async def ha_delete_settings(request: Request) -> dict:
    """Forget the saved connection; the environment values take over again."""
    st = request.app.state
    await haconn.clear(st.db)
    st.ha_saved = haconn.SavedConn()
    live = haconn.of(st)
    await haconn.rewire(st, live)
    log.info("home assistant saved connection removed: falling back to the environment "
             "(url=%s token=%s)", live.url_source, live.token_source)
    return _settings_response(live, removed=True)


class HaTestDraft(BaseModel):
    url: str | None = Field(default=None, max_length=haconn.URL_MAX)
    token: str | None = None


@router.post("/settings/test")
async def ha_test_settings(request: Request, draft: HaTestDraft | None = None) -> dict:
    """Probe an address and token **before** saving them, and say which part failed.

    Reaching ``/api/`` proves only the address, so this also makes an authenticated
    read: an address that answers is not the same claim as a token that works, and
    conflating them is exactly the "test only proved a port answered" weakness
    ``SECURITY.md`` lists for providers. A draft token here is used for the probe and
    is not written anywhere.
    """
    st = request.app.state
    cfg = haconn.of(st)
    url = cfg.url
    token = cfg.token
    if draft is not None and draft.url:
        url, err = haconn.clean_url(draft.url)
        if err:
            return {"ok": False, "stage": "url", "error": f"address: {err}",
                    "reachable": False, "token_ok": False, "entities": None}
        # A draft address with no draft token means "test this address with the token we
        # already have" — the common case when the address changed, not the credential.
        token = draft.token if isinstance(draft.token, str) else token
    probee = HAClient(url, token)
    try:
        out = await probee.probe()
    finally:
        await probee.close()
    out["ok"] = out["stage"] == "ok"
    # Never echo the token, not even as a mask: only whether one was used.
    out["used_token"] = bool(token)
    out["url"] = url
    if out["ok"]:
        log.info("home assistant connection test passed: url=%s entities=%s", url, out["entities"])
    else:
        log.warning("home assistant connection test failed at stage=%s url=%s — %s",
                    out["stage"], url, out["error"])
    return out


@router.get("/entities")
async def ha_entities(
    request: Request,
    domains: str = Query("light,switch,climate", description="comma-separated HA domains"),
    limit: int = Query(200, ge=1, le=1000),
) -> list[dict]:
    ha = _client(request)
    wanted = {d.strip() for d in domains.split(",") if d.strip()}
    use_cache = bool(ha.watch_connected and ha.cache)
    if use_cache:
        raw = [{"entity_id": eid, "state": c.get("state", ""),
                "attributes": c.get("attributes") or {}}
               for eid, c in ha.cache.items()]
    else:
        try:
            raw = await ha.get_states()
        except HAError as exc:
            raise _mapped(exc) from exc
    out = []
    for s in raw:
        entity_id = str(s.get("entity_id", ""))
        domain = entity_id.split(".", 1)[0]
        if domain not in wanted:
            continue
        attrs = s.get("attributes") or {}
        out.append({
            "entity_id": entity_id,
            "domain": domain,
            "state": str(s.get("state", "")),
            "friendly_name": str(attrs.get("friendly_name", entity_id)),
        })
        if len(out) >= limit:
            break
    return out


class ServiceCall(BaseModel):
    domain: str = Field(min_length=1, max_length=40)
    service: str = Field(min_length=1, max_length=40)
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("data")
    @classmethod
    def _bounded(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v, default=str)) > _MAX_DATA_CHARS:
            raise ValueError(f"data must stay under {_MAX_DATA_CHARS} characters")
        return v


@router.post("/call")
async def ha_call(request: Request, body: ServiceCall) -> dict:
    """The admin's own service call (Home Assistant page), not the assistant's.

    Deliberately not bound by a conversation profile's entity list — the operator is
    the human who owns those rules — but it is still domain-allowlisted and every call
    is logged with its target and parameter *names*, never values, so an unexpected
    change can be traced without putting anyone's spoken words in a log file.
    """
    cfg = haconn.of(request.app.state)
    if not _NAME_RE.match(body.domain) or not _NAME_RE.match(body.service):
        raise HTTPException(422, "domain/service must match ^[a-z][a-z0-9_]{0,40}$")
    if body.domain not in cfg.domains:
        raise HTTPException(403, f"domain {body.domain!r} is not in the allowed domains "
                                 f"({','.join(cfg.domains) or 'none'}) — change LF_HA_ALLOWED_DOMAINS "
                                 "or the list on the Home & devices page")
    ha = _client(request)
    target = body.data.get("entity_id") or body.data.get("device_id") or body.data.get("area_id")
    ids = [target] if isinstance(target, str) else [t for t in target if isinstance(t, str)] if isinstance(target, list) else []
    before = await ha.read_before(ids)  # snapshot first: "unchanged" needs something to compare to
    try:
        changed = await ha.call_service(body.domain, body.service, body.data)
    except HAError as exc:
        log.warning("admin service call failed: %s.%s target=%s params=%s — %s",
                    body.domain, body.service, target or "-",
                    ",".join(sorted(body.data)) or "-", exc.detail)
        raise _mapped(exc) from exc
    observed = await ha.read_back(ids)
    seen = "; ".join(f'{eid}={st}{"" if before.get(eid) != st else " (unchanged)"}'
                     for eid, st in observed.items())
    log.info("admin service call: %s.%s target=%s params=%s -> %s",
             body.domain, body.service, target or "-",
             ",".join(sorted(body.data)) or "-",
             seen or f"state not readable back (HA echoed {len(changed)} entity state(s))")
    # ``changed`` is what HA echoed, kept for the existing UI contract. ``observed`` is
    # the state we could actually read for the entities the call named — that is the
    # number that means something (ADR-093: an empty echo is normal on a real instance).
    return {"ok": True, "changed": len(changed), "observed": observed}
