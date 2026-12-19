"""One-click install routes: the plan card first, the run only on confirmation.

GET /providers/install/plans answers the "what would happen" question with the
exact command, the image, the port and the file that would be written, plus what
this machine can actually do (docker daemon reachable or not, the wheel already
importable or not). Nothing is started by a GET. POST only runs with confirm=true:
the first click shows the card, the second click runs it. Progress and honest
outcomes come back from GET /providers/install/jobs, whose statuses come from the
real probes -- "installed" only after the service answered.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request

from pydantic import BaseModel

from .auth import require_admin
from ..core.installs import SERVICE_BY_ID, ServiceInstaller, _now
from ..providers.failures import scrub_secrets

router = APIRouter(dependencies=[Depends(require_admin)])

RUNNING = ("running",)


class InstallBody(BaseModel):
    confirm: bool = False


@router.get("/providers/install/plans")
async def install_plans(request: Request) -> dict:
    """Every option the app can honestly offer per category, and what each one
    would do. Read-only: a plan says what would happen, it does not happen.
    """
    return await request.app.state.installer.plans()


@router.get("/providers/install/jobs")
async def install_jobs(request: Request) -> dict:
    """What each install did, step by step, in the tool's own words."""
    return {"jobs": request.app.state.install_jobs}


@router.post("/providers/install/{service_id}", status_code=202)
async def install_service(body: InstallBody, service_id: str, request: Request) -> dict:
    """Confirm-gated install of one service; progress via GET /providers/install/jobs."""
    if not body.confirm:
        raise HTTPException(400, "installing a service needs explicit confirmation "
                                 "(confirm: true) -- see GET /providers/install/plans first")
    svc = SERVICE_BY_ID.get(service_id)
    if svc is None:
        raise HTTPException(404, f"unknown service id: {service_id}")
    jobs: dict = request.app.state.install_jobs
    job = jobs.get(service_id)
    if job and job.get("status") in RUNNING:
        return {"status": "already_running", "job": job}
    jobs[service_id] = {"id": service_id, "kind": svc["kind"], "label": svc["label"],
                        "status": "running", "steps": [], "detail": "",
                        "started_at": _now()}
    installer: ServiceInstaller = request.app.state.installer

    async def _go() -> None:
        try:
            await installer.run(service_id, jobs)
        except Exception as exc:  # a crash says so; it never reads as "installed"
            cur = jobs[service_id]
            # Scrubbed because a package-manager failure prints the index URL it
            # used, and a private index carries its token there.
            why = f"{exc.__class__.__name__}: {scrub_secrets(str(exc))}"
            cur["steps"].append({"step": "install stopped", "ok": False, "detail": why})
            cur.update(status="failed", detail=why)

    request.app.state.install_tasks[service_id] = request.app.state.loop.create_task(_go())
    return {"status": "started", "id": service_id,
            "watch": "GET /providers/install/jobs"}
