"""Recent application log records over the wire (the Logs page).

The app already logs through the standard ``logging`` tree; this route exposes a
bounded ring of those records so the UI can show what actually happened instead
of a placeholder. Records exist only from the moment the handler is attached at
app startup — ``started_at`` says where the window begins, and nothing here is
synthetic.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .auth import require_admin

router = APIRouter(prefix="/logs", tags=["logs"], dependencies=[Depends(require_admin)])

_MAX_RECORDS = 500
_RING: deque[dict] = deque(maxlen=_MAX_RECORDS)
_STARTED_AT: list[str] = []  # one element once attached; kept as a list for the handler closure


class _RingHandler(logging.Handler):
    def __init__(self, ring: deque[dict], started_at: list[str]) -> None:
        self._ring = ring
        self._started_at = started_at
        super().__init__()

    def emit(self, record: logging.LogRecord) -> None:  # noqa: A003 - logging contract
        if not self._started_at:
            self._started_at.append(self._fmt_time(record))
        self._ring.append({
            "ts": self._fmt_time(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        })

    def _fmt_time(self, record: logging.LogRecord) -> str:
        return datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()


def attach() -> None:
    """Put the ring handler on the root logger (called once at app startup)."""
    handler = _RingHandler(_RING, _STARTED_AT)
    logging.root.addHandler(handler)


@router.get("")
async def logs(request: Request,
               level: str | None = Query(default=None),
               limit: int = Query(default=100, ge=1, le=_MAX_RECORDS),
               since: str | None = Query(default=None)):
    """Newest records first. ``level`` filters (DEBUG/INFO/WARNING/ERROR/CRITICAL),
    ``since`` is an ISO timestamp floor. An unknown level is refused with a hint
    rather than silently returning everything.
    """
    allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
    if level is not None and level.upper() not in allowed:
        raise HTTPException(422, f"unknown log level {level!r} (use: {', '.join(sorted(allowed))})")
    records = list(_RING)
    if level:
        want = level.upper()
        records = [r for r in records if r["level"] == want]
    if since:
        records = [r for r in records if r["ts"] >= since]
    records.reverse()
    return {"records": records[:limit], "returned": min(len(records), limit),
            "window_start": _STARTED_AT[0] if _STARTED_AT else None,
            "note": "records start when the app started logging; nothing is stored on disk here"}
