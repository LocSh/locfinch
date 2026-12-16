"""Home Assistant admin routes (Phase 7).

Honesty notes: only non-secret facts leave this router — the HA token is never
in any response or log. Entity states come from the WebSocket-pushed cache when
the push link is live (source: "push"); otherwise they are point-in-time REST
reads (source: "rest"), and the response says which. Service calls are
restricted to the LF_HA_ALLOWED_DOMAINS allowlist.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..core.ha import HAError
from .auth import require_admin

router = APIRouter(prefix="/ha", tags=["home-assistant"], dependencies=[Depends(require_admin)])

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")  # HA domain/service names


def _client(request: Request):
    ha = getattr(request.app.state, "ha", None)
    if ha is None:
        raise HTTPException(503, "Home Assistant integration is not configured (set LF_HA_URL and LF_HA_TOKEN)")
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
    settings = request.app.state.settings
    if not settings.ha_url:
        return {"configured": False,
                "hint": "set LF_HA_URL (http://homeassistant.local:8123) and LF_HA_TOKEN (long-lived access token)"}
    out = {"configured": True, "base_url": settings.ha_url,
           "allowed_domains": settings.ha_allowed_domains}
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


@router.post("/call")
async def ha_call(request: Request, body: ServiceCall) -> dict:
    settings = request.app.state.settings
    if not _NAME_RE.match(body.domain) or not _NAME_RE.match(body.service):
        raise HTTPException(422, "domain/service must match ^[a-z][a-z0-9_]{0,40}$")
    if body.domain not in settings.ha_allowed_domains:
        raise HTTPException(403, f"domain {body.domain!r} is not in LF_HA_ALLOWED_DOMAINS "
                                 f"({','.join(settings.ha_allowed_domains)})")
    ha = _client(request)
    try:
        changed = await ha.call_service(body.domain, body.service, body.data)
    except HAError as exc:
        raise _mapped(exc) from exc
    return {"ok": True, "changed": len(changed)}
