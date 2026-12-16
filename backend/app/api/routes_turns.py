"""Turn + interrupt endpoints (text path until audio lands in Phase 3)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import require_admin

router = APIRouter(dependencies=[Depends(require_admin)])


class TurnBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/sessions/{session_id}/turns", status_code=202)
async def start_turn(session_id: str, body: TurnBody, request: Request) -> dict:
    sessions = request.app.state.sessions
    session = sessions.get(session_id)
    if not session or session.status == "closed":
        raise HTTPException(404, "session not found")
    turn_id, gen = request.app.state.orchestrator.start_turn(session, body.text)
    return {"turn_id": turn_id, "generation_id": gen}


@router.post("/sessions/{session_id}/interrupt")
async def interrupt(session_id: str, request: Request) -> dict:
    sessions = request.app.state.sessions
    session = sessions.get(session_id)
    if not session or session.status == "closed":
        raise HTTPException(404, "session not found")
    gen = request.app.state.orchestrator.interrupt(session)
    return {"generation_id": gen}
