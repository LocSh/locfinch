from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from pathlib import Path

from ..core import confirm, ha_tools
from .auth import require_admin
from . import routes_webrtc

router = APIRouter(prefix="/sessions", tags=["sessions"], dependencies=[Depends(require_admin)])


@router.get("")
async def list_sessions(request: Request):
    """Session history, newest first: the DB rows plus what is live now and which
    sessions have a call recording on disk. Transcripts are streaming-only (they
    are never stored), so this list carries ids, timing, status and recordings —
    no conversation text is implied.
    """
    rows = await request.app.state.db.fetchall(
        "SELECT id, profile_id, status, created_at, updated_at FROM sessions ORDER BY updated_at DESC",
        (),
    )
    rec_root = Path(request.app.state.settings.data_dir) / "recordings"
    out = []
    for r in rows:
        live = request.app.state.sessions.get(r["id"])
        rec_dir = rec_root / r["id"]
        out.append({
            "session_id": r["id"],
            "profile_id": r["profile_id"],
            "status": live.status if live else r["status"],
            "live": bool(live),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "recordings": sorted(p.name for p in rec_dir.glob("*.wav")) if rec_dir.is_dir() else [],
        })
    return {"sessions": out, "total": len(out)}


@router.post("", status_code=201)
async def create_session(request: Request, body: dict | None = None):
    profiles = request.app.state.profiles
    body = body or {}
    profile_id = body.get("profile_id")
    # A session may name the voice it answers in (ADR-064). The name is not checked
    # against a list here: pages that can enumerate voices ask the engine, and an
    # engine that cannot enumerate may still be named -- the same rule a provider
    # card follows. The session reports what it holds, so nothing has to guess.
    voice = str(body.get("voice") or "").strip()
    if len(voice) > 120:
        raise HTTPException(422, "voice name too long")
    if not profile_id:
        active = await profiles.get_active()
        if not active:
            raise HTTPException(500, "no active profile configured")
        profile_id = active.id
    try:
        sess = await request.app.state.sessions.create(profile_id)
    except KeyError as e:
        raise HTTPException(404, str(e))
    sess.tts_voice = voice
    # Snapshot the profile's barge-in policy onto the session (changing the
    # profile later does not affect sessions already running).
    prof = await profiles.get(profile_id)
    if prof:
        sess.interruption_mode = prof.doc.interruption.mode
        sess.smart_speech_ms = prof.doc.interruption.smart_speech_ms
        sess.vad_override = prof.doc.vad.model_dump(exclude_none=True)
        sess.ha_allowed_entities = list(prof.doc.home_assistant.allowed_entities)
        sess.ha_confirm_entities = list(prof.doc.home_assistant.confirm_entities)
    return {
        "session_id": sess.id,
        "profile_id": sess.profile_id,
        "ws_token": sess.ws_token,
        "status": sess.status,
        "interruption_mode": sess.interruption_mode,
        "smart_speech_ms": sess.smart_speech_ms,
        "vad_override": sess.vad_override,
        "ha_allowed_entities": sess.ha_allowed_entities,
        "ha_confirm_entities": sess.ha_confirm_entities,
        "voice": sess.tts_voice,
    }


@router.get("/{session_id}")
async def get_session(request: Request, session_id: str):
    sess = request.app.state.sessions.get(session_id)
    if not sess:
        raise HTTPException(404, "session not found")
    return {
        "session_id": sess.id,
        "profile_id": sess.profile_id,
        "status": sess.status,
        "generation": sess.generation,
        "interruption_mode": sess.interruption_mode,
        "smart_speech_ms": sess.smart_speech_ms,
        "vad_override": sess.vad_override,
        "ha_allowed_entities": sess.ha_allowed_entities,
        "ha_confirm_entities": sess.ha_confirm_entities,
        "pending_confirms": confirm.pending_list(sess),
        "speak": sess.speak,
        "voice": sess.tts_voice,
    }


@router.post("/{session_id}/confirm")
async def resolve_confirm(request: Request, session_id: str, body: dict):
    """Approve or deny a pending HA action (Voice-page card). Approval re-runs the
    call through the FULL allowlist enforcement (domain + per-profile entities);
    nothing bypasses the rules. One pending action per confirm_id, resolved once."""
    sess = request.app.state.sessions.get(session_id)
    if sess is None or sess.status == "closed":
        raise HTTPException(404, "session not found or closed")
    cid = str(body.get("confirm_id", ""))
    confirm.prune(sess)
    pending = sess.pending_confirms.pop(cid, None)
    if pending is None:
        raise HTTPException(404, "no pending confirmation with that id (resolved or expired)")
    approve = bool(body.get("approve", False))
    ha = getattr(request.app.state, "ha", None)
    name, args = pending["name"], pending["args"]
    if not approve:
        _pub(request, sess, pending["turn_id"], "denied by user", approved=False)
        return {"session_id": session_id, "confirm_id": cid, "approved": False,
                "executed": False, "result": "denied by user"}
    if ha is None:
        _pub(request, sess, pending["turn_id"], "denied: Home Assistant is not configured",
             approved=True)
        return {"session_id": session_id, "confirm_id": cid, "approved": True,
                "executed": False, "result": "denied: Home Assistant is not configured"}
    allowed = list(request.app.state.settings.ha_allowed_domains)
    result = await ha_tools.execute(ha, allowed, name, args, sess.ha_allowed_entities)
    ok = not result.startswith(("denied:", "home assistant error:", "tool execution failed:"))
    _pub(request, sess, pending["turn_id"], result, approved=True, ok=ok)
    return {"session_id": session_id, "confirm_id": cid, "approved": True,
            "executed": True, "ok": ok, "result": result[:300]}


def _pub(request: Request, sess, turn_id: str, result: str, *, approved: bool,
         ok: bool | None = None) -> None:
    from ..events.schemas import EventType, make_event
    payload: dict = {"confirm_result": result[:300], "approved": approved}
    if ok is not None:
        payload["ok"] = ok
    request.app.state.bus.publish(make_event(
        EventType.TOOL_CONFIRM_RESOLVED, sess.id, turn_id=turn_id,
        generation_id=sess.generation, payload=payload,
    ))


@router.post("/{session_id}/speak")
async def set_speak(request: Request, session_id: str, body: dict):
    """Per-session toggle: does the assistant speak replies over the WebRTC
    downlink? In-memory only (reverts to default on restart)."""
    sess = request.app.state.sessions.get(session_id)
    if sess is None or sess.status == "closed":
        raise HTTPException(404, "session not found or closed")
    sess.speak = bool(body.get("enabled", True))
    return {"session_id": session_id, "speak": sess.speak}


@router.post("/{session_id}/voice")
async def set_voice(request: Request, session_id: str, body: dict):
    """The voice this session answers in (ADR-064). "" returns it to whatever the
    default engine was built with. The name is not validated against a list: the
    page offers the voices the running engine enumerates, and an engine that
    cannot enumerate may still be named by hand -- the rule provider cards follow.
    In-memory only, like `speak`; the downlink reads it per sentence."""
    sess = request.app.state.sessions.get(session_id)
    if sess is None or sess.status == "closed":
        raise HTTPException(404, "session not found or closed")
    voice = str(body.get("voice") or "").strip()
    if len(voice) > 120:
        raise HTTPException(422, "voice name too long")
    sess.tts_voice = voice
    return {"session_id": session_id, "voice": sess.tts_voice}


@router.post("/{session_id}/close", status_code=200)
async def close_session(request: Request, session_id: str):
    sess = request.app.state.sessions.get(session_id)
    if not sess:
        raise HTTPException(404, "session not found")
    await routes_webrtc.close_webrtc(request.app.state, session_id)
    request.app.state.orchestrator.cancel_session(session_id)
    await request.app.state.sessions.close(session_id)
    return {"session_id": session_id, "status": "closed"}
