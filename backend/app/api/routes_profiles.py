from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ..core.profiles import ProfileDoc
from .auth import require_admin

router = APIRouter(prefix="/profiles", tags=["profiles"], dependencies=[Depends(require_admin)])


@router.get("")
async def list_profiles(request: Request):
    return [p.model_dump() for p in await request.app.state.profiles.list()]


@router.get("/active")
async def active_profile(request: Request):
    p = await request.app.state.profiles.get_active()
    if not p:
        raise HTTPException(404, "no active profile")
    return p.model_dump()


@router.get("/{profile_id}")
async def get_profile(request: Request, profile_id: str):
    p = await request.app.state.profiles.get(profile_id)
    if not p:
        raise HTTPException(404, "profile not found")
    return p.model_dump()


@router.post("", status_code=201)
async def create_profile(request: Request, doc: ProfileDoc):
    p = await request.app.state.profiles.create(doc)
    return p.model_dump()


@router.put("/{profile_id}")
async def update_profile(request: Request, profile_id: str, doc: ProfileDoc):
    p = await request.app.state.profiles.update(profile_id, doc)
    if not p:
        raise HTTPException(404, "profile not found")
    return p.model_dump()


@router.delete("/{profile_id}", status_code=204)
async def delete_profile(request: Request, profile_id: str, purge_sessions: bool = False):
    """409 when the profile has session history; history is only destroyed on
    an explicit ?purge_sessions=true (sessions.profile_id is an FK — silently
    wiping audit rows would be worse than refusing)."""
    pm = request.app.state.profiles
    if not await pm.get(profile_id):
        raise HTTPException(404, "profile not found")
    n = await pm.session_count(profile_id)
    if n:
        if not purge_sessions:
            raise HTTPException(
                409,
                f"profile has {n} session(s) in history; retry with ?purge_sessions=true to delete them too",
            )
        await pm.delete_sessions(profile_id)
    if not await pm.delete(profile_id):
        raise HTTPException(404, "profile not found")


@router.post("/{profile_id}/duplicate", status_code=201)
async def duplicate_profile(request: Request, profile_id: str):
    p = await request.app.state.profiles.duplicate(profile_id)
    if not p:
        raise HTTPException(404, "profile not found")
    return p.model_dump()


@router.post("/{profile_id}/activate")
async def activate_profile(request: Request, profile_id: str):
    p = await request.app.state.profiles.activate(profile_id)
    if not p:
        raise HTTPException(404, "profile not found")
    return p.model_dump()
