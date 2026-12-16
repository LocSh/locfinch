"""Control WebSocket: /ws/control?session_id=..&token=..

Server → client: event-envelope JSON (events/schemas.Event v1).
Client → server (Phase 1 minimal): {"type": "ping"} → {"type": "pong"}.
Conversation commands arrive with later phases.
"""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..events.schemas import Event

log = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/control")
async def control_socket(ws: WebSocket, session_id: str, token: str) -> None:
    sm = ws.app.state.sessions
    if not sm.get(session_id) or not sm.check_ws_token(session_id, token):
        await ws.close(code=4401)
        return
    if sm.get(session_id).status == "closed":
        await ws.close(code=4409)
        return

    bus = ws.app.state.bus
    queue = bus.subscribe(session_id)
    await ws.accept()
    await sm.mark_connected(session_id)
    log.info("ws connected session=%s", session_id)

    async def pump_events() -> None:
        while True:
            ev: Event = await queue.get()
            await ws.send_text(ev.to_json())

    pump = asyncio.create_task(pump_events())
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send_text(json.dumps({"type": "error", "detail": "invalid json"}))
                continue
            if msg.get("type") == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
            # Unknown command types are ignored for forward compatibility.
    except WebSocketDisconnect:
        pass
    finally:
        pump.cancel()
        bus.unsubscribe(session_id, queue)
        await sm.mark_disconnected(session_id)
        log.info("ws disconnected session=%s", session_id)
        # Orphan guard: a closed tab must not leave a live mic/PeerConnection.
        from ..api.routes_webrtc import schedule_webrtc_orphan_check
        schedule_webrtc_orphan_check(ws.app.state, session_id)
