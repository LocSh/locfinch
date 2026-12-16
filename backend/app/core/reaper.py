"""Abandoned-session teardown (ADR-023).

Without this, a session whose browser went away mid-call keeps its WebRTC peer
connection, VAD task and recorder alive until the backend shuts down: nothing
in the browser is left to press "hang up". LF_SESSION_DISCONNECTED_TTL_S bounds
how long that may happen; 0 disables the sweep.

A reaped session goes through exactly the same teardown as POST
/sessions/{id}/close (WebRTC down, live turn cancelled, session closed) — which
also finalizes any in-progress call recording (ADR-018).
"""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("locfinch.reaper")

REAP_INTERVAL_S = 5.0


async def reap_once(state, ttl_s: int) -> list[str]:
    """Close every session abandoned longer than ttl_s. Returns the ids reaped."""
    from ..api import routes_webrtc

    if ttl_s <= 0:
        return []
    sm = state.sessions
    reaped: list[str] = []
    for sid in sm.stale_ids(ttl_s):
        log.info("reaping abandoned session %s (idle over %ss)", sid, ttl_s)
        try:
            await routes_webrtc.close_webrtc(state, sid)
            state.orchestrator.cancel_session(sid)
            await sm.close(sid)
            reaped.append(sid)
        except Exception:
            log.exception("reaper: teardown of %s failed", sid)
    return reaped


async def reap_loop(state, ttl_s: int, interval_s: float = REAP_INTERVAL_S) -> None:
    """Background sweep started by the app lifespan; a throw never stops the loop."""
    while True:
        await asyncio.sleep(interval_s)
        try:
            await reap_once(state, ttl_s)
        except Exception:
            log.exception("reaper: sweep failed, continuing")
