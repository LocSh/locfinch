from __future__ import annotations

from fastapi import APIRouter

from .. import __version__
from ..events.schemas import utcnow

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "time": utcnow().isoformat()}


@router.get("/version")
async def version() -> dict:
    return {"app": "locfinch", "version": __version__, "event_protocol": 1}
