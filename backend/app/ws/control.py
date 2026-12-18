"""Control WebSocket: /ws/control?session_id=..&ticket=..

Server -> client: event-envelope JSON (events/schemas.Event v1).
Client -> server: {"type": "ping"} -> {"type": "pong"}; other command types are
ignored for forward compatibility, and nothing here accepts audio or large bodies.

How a socket gets in (ADR-071):

1. The client calls POST /api/v1/sessions/{id}/ws-ticket with the admin bearer and
   gets a pass that is good for **one** connect and expires in WS_TICKET_TTL_S.
2. The connect carries that pass in the address. It is consumed here, on the way in,
   so the address that an access log or a browser might have recorded describes
   something that cannot be replayed. This is why the session's own long-lived
   token is no longer the thing in the query string.
3. A browser handshake must come from this same address or from an origin in
   cors_origins. A client that sends no Origin at all is not a browser and gets in
   on the pass alone.
4. One socket per session: a newer connect replaces the older one, which the server
   closes with 4409. The replaced socket then sees that the session's epoch moved
   and leaves the disconnect bookkeeping (and the WebRTC orphan check) to the socket
   that now owns the session, so a second tab cannot tear down a live call.
5. LF_WS_ALLOW_SESSION_TOKEN=true lets a client present the session token instead,
   for a client that cannot mint a pass. Off by default, because that token is a
   secret that lives as long as the session and would be sitting in the address.

Nothing here tells the peer **which** gate failed. A rejection before the handshake
completes never reaches the peer as a message at all: under uvicorn it is a plain
HTTP 403 with no body, and the code below (4403/4401/4409) plus the reason are for
the server log, where whoever runs the box can read them. Verified live on the maintainer's own box rather than assumed.
"""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..events.schemas import Event

log = logging.getLogger(__name__)
router = APIRouter()

# The client sends commands, not media: a ping is a dozen bytes. The cap is here so
# a peer cannot make this handler hold a body of its choosing.
MAX_WS_TEXT_BYTES = 8 * 1024


def _origin_allowed(ws: WebSocket) -> bool:
    """Same address, or an origin the operator allowlisted for CORS (ADR-071).

    "Same address" is compared against the Host the handshake arrived at, which is
    what makes a phone on the LAN or a reverse-proxied install work without naming
    every address in cors_origins. A page on some other site sends an Origin that
    matches neither, and does not get in.
    """
    origin = ws.headers.get("origin")
    if origin is None:
        return True  # not a browser: no Origin to check, so the pass has to carry it
    settings = ws.app.state.settings
    if "*" in settings.cors_origins or origin in settings.cors_origins:
        return True
    scheme = "https" if ws.scope.get("scheme") in ("https", "wss") else "http"
    host = ws.headers.get("host") or ""
    return bool(host) and origin == f"{scheme}://{host}"


@router.websocket("/ws/control")
async def control_socket(
    ws: WebSocket, session_id: str | None = None, ticket: str | None = None, token: str | None = None
) -> None:
    sm = ws.app.state.sessions
    settings = ws.app.state.settings

    if not _origin_allowed(ws):
        log.warning("ws refused: origin not allowed session=%s origin=%s", session_id, ws.headers.get("origin"))
        await ws.close(code=4403)
        return

    owner = sm.take_ws_ticket(ticket or "")
    if owner is None and token and settings.ws_allow_session_token and sm.check_ws_token(session_id or "", token):
        # The opt-in path, said out loud once per connect: on this box the address
        # does carry a session-lifetime secret, and that is a choice, not an accident.
        log.warning("ws on a session token because LF_WS_ALLOW_SESSION_TOKEN is on session=%s", session_id)
        owner = session_id
    if owner is None:
        await ws.close(code=4401)
        return
    if session_id and session_id != owner:
        # The pass names the session it was minted for; it does not become a pass
        # for whichever id happens to sit next to it in the address.
        log.warning("ws refused: pass does not belong to that session pass=%s session=%s", owner, session_id)
        await ws.close(code=4401)
        return

    sess = sm.get(owner)
    if sess is None or sess.status == "closed":
        await ws.close(code=4409)
        return

    bus = ws.app.state.bus
    queue = bus.subscribe(owner)
    epoch = await sm.hand_over_socket(owner, ws)
    await ws.accept()
    await sm.mark_connected(owner)
    log.info("ws connected session=%s epoch=%d", owner, epoch)

    async def pump_events() -> None:
        while True:
            ev: Event = await queue.get()
            await ws.send_text(ev.to_json())

    pump = asyncio.create_task(pump_events())
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw.encode("utf-8")) > MAX_WS_TEXT_BYTES:
                await ws.send_text(json.dumps({"type": "error", "detail": "message too long"}))
                await ws.close(code=1009)
                break
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send_text(json.dumps({"type": "error", "detail": "invalid json"}))
                continue
            if not isinstance(msg, dict):
                await ws.send_text(json.dumps({"type": "error", "detail": "expected a JSON object"}))
                continue
            if msg.get("type") == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
            # Unknown command types are ignored for forward compatibility.
    except WebSocketDisconnect:
        pass
    finally:
        pump.cancel()
        bus.unsubscribe(owner, queue)
        mine = sm.release_socket(owner, ws)
        now = sm.get(owner)
        if mine and (now is None or now.ws_epoch == epoch):
            await sm.mark_disconnected(owner)
            log.info("ws disconnected session=%s epoch=%d", owner, epoch)
            # Orphan guard: a closed tab must not leave a live mic/PeerConnection.
            from ..api.routes_webrtc import schedule_webrtc_orphan_check
            schedule_webrtc_orphan_check(ws.app.state, owner)
        else:
            log.info("ws socket replaced session=%s epoch=%d", owner, epoch)
