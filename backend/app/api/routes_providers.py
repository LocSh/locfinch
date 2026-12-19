"""Provider discovery/test endpoints. Model pulls require explicit confirm."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .auth import require_admin
from ..providers.llm.ollama import OllamaLLM, ProviderError
from ..providers.failures import scrub_secrets
from ..core.discover import scan
from ..core.voicepresets import presets_payload
from ..core.docnames import names_payload

router = APIRouter(dependencies=[Depends(require_admin)])


def _provider(request: Request, pid: str):
    p = request.app.state.registry.get_llm(pid)
    if p is None:
        raise HTTPException(404, f"unknown provider: {pid}")
    return p


@router.get("/providers")
async def list_providers(request: Request) -> dict:
    return request.app.state.registry.describe()


@router.post("/providers/llm/{pid}/test")
async def test_provider(pid: str, request: Request) -> dict:
    report = await _provider(request, pid).test()
    return {"ok": report.ok, "detail": report.detail, "latency_ms": report.latency_ms}


@router.get("/providers/llm/{pid}/models")
async def list_models(pid: str, request: Request) -> dict:
    try:
        models = await _provider(request, pid).list_models()
    except ProviderError as exc:
        raise HTTPException(502, scrub_secrets(str(exc))) from exc
    return {"models": [m.__dict__ for m in models]}


@router.get("/providers/llm/{pid}/model")
async def model_info(pid: str, request: Request, name: str) -> dict:
    p = _provider(request, pid)
    if not isinstance(p, OllamaLLM):
        raise HTTPException(400, "model info not supported by this provider")
    try:
        caps = await p.model_capabilities(name)
    except ProviderError as exc:
        raise HTTPException(502, scrub_secrets(str(exc))) from exc
    return {"name": name, "capabilities": caps, "supports_tools": "tools" in caps}


class PullBody(BaseModel):
    model: str
    confirm: bool = False


# How many pulls one process keeps progress for. A pull is admin-initiated and
# confirmed, so this is not a defence against a stranger; it is the rule that stops
# a page left open, or a script looping the route, from growing two dictionaries and
# holding a finished task object per entry forever.
MAX_TRACKED_PULLS = 32


@router.post("/providers/ollama/pull", status_code=202)
async def pull_model(body: PullBody, request: Request) -> dict:
    """Explicit, confirmed model pull; progress via GET /providers/ollama/pulls."""
    if not body.confirm:
        raise HTTPException(400, "pulling a model requires explicit confirmation (confirm: true)")
    pulls: dict = request.app.state.pulls
    if body.model in pulls and pulls[body.model]["status"] == "pulling":
        return {"status": "already_running", "model": body.model}
    if len(pulls) >= MAX_TRACKED_PULLS:
        # Make room from the oldest finished pull (dicts keep insertion order). If
        # every slot is still pulling, say so rather than dropping a live download.
        finished = [k for k, v in pulls.items() if v["status"] != "pulling"]
        if not finished:
            raise HTTPException(429, f"{MAX_TRACKED_PULLS} model pulls are already running "
                                     "on this box; wait for one to finish")
        del pulls[finished[0]]
        request.app.state.pull_tasks.pop(finished[0], None)
    pulls[body.model] = {"status": "pulling", "completed": 0, "total": 0, "detail": ""}

    async def _run() -> None:
        ollama: OllamaLLM = request.app.state.registry.get_llm("ollama")
        st = pulls[body.model]
        try:
            async for prog in ollama.pull(body.model):
                st.update({k: v for k, v in prog.items() if v is not None})
            st["status"] = "complete"
        except ProviderError as exc:
            st.update({"status": "error", "detail": str(exc)})

    request.app.state.pull_tasks[body.model] = request.app.state.loop.create_task(_run())
    return {"status": "started", "model": body.model}


@router.get("/providers/ollama/pulls")
async def pull_status(request: Request) -> dict:
    return {"pulls": request.app.state.pulls}


@router.get("/providers/discover")
async def discover(request: Request) -> dict:
    """Parallel, read-only auto-scan of services this box can speak through.

    Honest rows only: every detection names the route that answered. Nothing
    here mutates settings or re-registers providers — wiring a service stays an
    explicit Providers/config action.
    """
    settings = request.app.state.settings
    return await scan(ollama_base_url=settings.ollama_base_url)


@router.get("/providers/presets")
async def voice_presets(request: Request) -> dict:
    """Curated presets in one payload: verified voice ids (Kokoro, Piper weights
    on disk, Goldfinch/Junco) plus the model/voice names each provider's OWN
    documentation prints (ADR-052 — core/docnames.py, a dated snapshot whose
    sources the cards link; where a service has a live list endpoint, that
    live answer wins over these names). Surfaced where the UI shows provider/voice
    config; the wizard offers them in its Model/Voice dropdowns so a first-time
    user never has to guess an id."""
    return {**presets_payload(), **names_payload()}
