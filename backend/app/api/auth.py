"""Admin auth: shared bearer token (ADR-011). If admin_token is unset, dev mode (warning logged once)."""
from __future__ import annotations

import hmac
import logging

from fastapi import Header, HTTPException, Request

log = logging.getLogger(__name__)

# ADR-060 ships this box with no admin token, so the line below is the log's record
# of that posture — it must stay. What must not stay is the FLOOD: it used to be
# written on every admin request, and the set-up page reads about nine admin routes
# every five seconds, so one open page buried the log in ~100 identical warnings a
# minute and pushed everything else off the screen. It is now said once per process,
# and after that only as a count, so a long-running dev box still cannot forget it.
_DEV_WARN_EVERY = 100
_dev_admin_requests = 0


def _reset_dev_warning() -> None:
    """Put the counter back to zero. Used by the guard test, nothing in the app."""
    global _dev_admin_requests
    _dev_admin_requests = 0


def _note_dev_mode() -> None:
    """The first dev-mode admin request gets the warning; every _DEV_WARN_EVERYth gets the count."""
    global _dev_admin_requests
    _dev_admin_requests += 1
    if _dev_admin_requests == 1:
        log.warning("admin_token unset — admin endpoints are unauthenticated (dev mode only)")
    elif _dev_admin_requests % _DEV_WARN_EVERY == 0:
        log.warning("admin_token still unset — %d admin requests served unauthenticated since that warning (dev mode only)",
                    _dev_admin_requests)


async def require_admin(request: Request, authorization: str | None = Header(default=None)) -> None:
    token = request.app.state.settings.admin_token
    if not token:
        _note_dev_mode()
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not supplied or not hmac.compare_digest(supplied, token):
        raise HTTPException(status_code=401, detail="invalid or missing admin token")
