"""Admin auth: shared bearer token (ADR-011).

ADR-070) changed what "no token" means: at startup the token is resolved
from LF_ADMIN_TOKEN, then ``<data_dir>/admin_token``, then generated on the first run —
so an unset environment variable no longer opens this API. Serving admin routes without
a token now requires the operator to have asked for it (``LF_ALLOW_UNAUTHENTICATED``).
A warning in the log is not a security control; it is only the record of one.
"""
from __future__ import annotations

import hmac
import logging
import time

from fastapi import Header, HTTPException, Request

log = logging.getLogger(__name__)

# ADR-063 keeps its rule: when an unauthenticated box IS deliberate, the log still says
# so, but not once per request. The set-up page reads about nine admin routes every five
# seconds, so the per-request version buried the log in ~100 identical warnings a minute.
# It is said once per process, and after that only as a count.
_DEV_WARN_EVERY = 100
_dev_admin_requests = 0


def _reset_dev_warning() -> None:
    """Put the counter back to zero. Used by the guard test, nothing in the app."""
    global _dev_admin_requests
    _dev_admin_requests = 0


def _note_dev_mode() -> None:
    """The first unauthenticated admin request gets the warning; every _DEV_WARN_EVERYth gets the count."""
    global _dev_admin_requests
    _dev_admin_requests += 1
    if _dev_admin_requests == 1:
        log.warning("LF_ALLOW_UNAUTHENTICATED — admin endpoints are unauthenticated because "
                    "the operator asked for that (dev mode only)")
    elif _dev_admin_requests % _DEV_WARN_EVERY == 0:
        log.warning("admin auth still disabled by request — %d admin requests served "
                    "unauthenticated since that warning (dev mode only)", _dev_admin_requests)


# --- wrong-token throttle (ADR-072) ------------------------------------
# Why this exists and what it deliberately does not cover. The token the app generates
# is 32 random bytes, so guessing it is not a practical attack against this box; the
# rule protects the case the operator controls, a token typed into .env that may be
# short or reused. It counts **only requests that carried a token and got it wrong**:
# a set-up page that has not been given the token yet sends none at all, and the app's
# own dashboard polls about nine admin routes every five seconds, so counting those
# would lock the maintainer out of the very page where the token is meant to be pasted.
# State lives on the app instance, not in a module global, because a process can serve
# several apps (and the tests build one per case).
GUESS_WINDOW_S = 60.0
GUESS_LIMIT = 10
_TRACKED_ADDRESSES = 512


def _guess_state(request: Request) -> dict[str, list[float]]:
    state: dict[str, list[float]] | None = getattr(request.app.state, "admin_guesses", None)
    if state is None:
        state = {}
        request.app.state.admin_guesses = state
    return state


def _too_many_guesses(request: Request) -> HTTPException | None:
    """Record one wrong token for this address; raise the 429 once the window is full."""
    now = time.monotonic()
    state = _guess_state(request)
    addr = (request.client.host if request.client else "unknown")
    hits = [t for t in state.get(addr, []) if now - t < GUESS_WINDOW_S]
    hits.append(now)
    if len(state) >= _TRACKED_ADDRESSES and addr not in state:
        # The throttle must not become the thing that grows without bound.
        for stale in [k for k, v in state.items()
                      if not v or now - v[-1] >= GUESS_WINDOW_S]:
            del state[stale]
        while len(state) >= _TRACKED_ADDRESSES:
            del state[min(state, key=lambda k: state[k][-1])]
    state[addr] = hits
    if len(hits) > GUESS_LIMIT:
        retry = int(GUESS_WINDOW_S - (now - hits[0])) + 1
        log.warning("more than %d wrong admin tokens from %s in %ds — refusing further "
                    "guesses for %ds (the token is shown by `python -m app.admin_token --show`)",
                    GUESS_LIMIT, addr, GUESS_WINDOW_S, retry)
        return HTTPException(
            status_code=429,
            detail=(f"more than {GUESS_LIMIT} wrong admin tokens from this address in "
                    f"{GUESS_WINDOW_S:.0f} seconds. Wait {retry}s, or read the token in "
                    "force with `python -m app.admin_token --show` (in Docker: "
                    "`docker compose exec orchestrator python -m app.admin_token --show`) "
                    "and paste that."),
            headers={"Retry-After": str(retry)},
        )
    return None


async def require_admin(request: Request, authorization: str | None = Header(default=None)) -> None:
    settings = request.app.state.settings
    token = settings.admin_token
    if not token:
        if not settings.allow_unauthenticated:
            # Unreachable on a normally started app (startup resolves a token), but this
            # is the chokepoint: if state is ever inconsistent, close the door.
            log.error("admin token is unset and LF_ALLOW_UNAUTHENTICATED is false — "
                      "refusing the request (a startup bug, not a policy)")
            raise HTTPException(status_code=503, detail="admin authentication is not configured")
        _note_dev_mode()
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if supplied and hmac.compare_digest(supplied, token):
        return  # the right token always works, even from an address already being throttled
    if not supplied:
        raise HTTPException(status_code=401, detail="invalid or missing admin token")
    refused = _too_many_guesses(request)
    if refused is not None:
        raise refused
    raise HTTPException(status_code=401, detail="invalid or missing admin token")
