"""System status + runtime-tunable settings (Phase 6 groundwork).

Honesty notes: the GET surface exposes only non-secret facts (no tokens, no
secret-key material). VAD settings apply to NEW WebRTC offers/sessions; tasks
already running keep the settings they started with.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .. import __version__
from ..core import failurelog, haconn
from ..core.modelmem import UnknownProvider, loaded_by_provider, unload_models
from ..core.reaper import REAP_INTERVAL_S
from ..core.vad import VAD_DEFAULTS, VAD_LIMITS
from ..events import schemas
from .auth import require_admin

router = APIRouter(prefix="/system", tags=["system"], dependencies=[Depends(require_admin)])

# VAD_LIMITS lives in core/vad.py — single source shared with per-profile
# override validation. Mirrored client-side from the GET response.


async def load_vad_cfg(db) -> dict:
    row = await db.fetchone("SELECT value FROM app_settings WHERE key = 'vad'")
    cfg = dict(VAD_DEFAULTS)
    if row:
        try:
            saved = json.loads(row["value"])
            cfg.update({k: v for k, v in saved.items() if k in VAD_DEFAULTS})
        except (ValueError, TypeError):  # corrupted row -> defaults
            pass
    return cfg


class VadPatch(BaseModel):
    start_threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    end_threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    min_silence_ms: int | None = Field(default=None, ge=100, le=3000)
    max_speech_s: float | None = Field(default=None, ge=5.0, le=120.0)
    pad_ms: int | None = Field(default=None, ge=0, le=500)


@router.get("")
async def system_status(request: Request) -> dict:
    st = request.app.state
    settings = st.settings
    ha_cfg = haconn.of(st)
    return {
        "version": __version__,
        # event protocol read from the enum the wire Event validates against — never a
        # hand-copied number that can drift from what the bus actually emits
        "event_protocol": schemas.EVENT_PROTOCOL_VERSION,
        "auth": "token" if settings.admin_token else "dev",
        # where that token came from (ADR-070) — the UI says "generated on this box's
        # first run" rather than implying the operator configured one they never set
        "auth_source": getattr(request.app.state, "admin_token_source", "unknown"),
        "turn_configured": bool(getattr(settings, "ice_turn_url", None)),
        "ollama_base_url": settings.ollama_base_url,
        # effective default LLM model for profiles that name none; null = the provider's
        # list order (a guess, not a setting — set LF_LLM_MODEL to stop it)
        "llm_default_model": settings.llm_model or None,
        # session reaper: does an abandoned session get torn down on its own? 0 = off.
        # ttl counts from the moment the control socket (or WebRTC peer) is lost, never
        # from silence — a live, quiet session is never reaped.
        "session_reaper": (
            {"on": True, "ttl_s": settings.session_disconnected_ttl_s, "sweep_s": REAP_INTERVAL_S}
            if settings.session_disconnected_ttl_s > 0
            else {"on": False, "ttl_s": 0, "sweep_s": REAP_INTERVAL_S}
        ),
        # recording retention (ADR-059, the maintainer's pick 2026-12-13): a COUNT of sessions
        # keeps its audio, not a byte quota and not a wall-clock age. Only finished
        # sessions are swept — a session whose recorder is still live is never touched.
        "recording_retention": (
            {"on": True, "max_sessions": settings.recording_max_sessions}
            if settings.recording_max_sessions > 0
            else {"on": False, "max_sessions": 0}
        ),
        "vad_model": "silero-vad v6 (ONNX, vendored, CPU)",
        "vad": st.vad_cfg,
        "vad_limits": VAD_LIMITS,
        "vad_defaults": VAD_DEFAULTS,
        # segment-mode STT only if configured; "mode": "segment" is deliberate —
        # batch transcription after speech ends, never advertised as streaming
        "stt": {"engine": st.stt.name, "model": st.stt.model_id, "mode": "segment"}
        if getattr(st, "stt", None) else None,
        # TTS engine if configured; mock_tts = tones (plumbing check), NOT speech
        "tts": {"engine": st.tts.name} if getattr(st, "tts", None) else None,
        # Home Assistant: configured state and where the address came from. The token is
        # never in here, not even its value masked — just whether one exists (ADR-094).
        "home_assistant": ({"configured": True, "base_url": ha_cfg.url,
                            "url_source": ha_cfg.url_source,
                            "has_token": bool(ha_cfg.token),
                            "allowed_domains": list(ha_cfg.domains)}
                           if ha_cfg.configured else {"configured": False}),
    }


@router.put("/vad")
async def put_vad(request: Request, patch: VadPatch) -> dict:
    st = request.app.state
    cfg = dict(st.vad_cfg)
    cfg.update(patch.model_dump(exclude_none=True))
    if cfg["end_threshold"] >= cfg["start_threshold"]:
        # hysteresis requires the end threshold to sit below the start one
        raise HTTPException(422, "end_threshold must be strictly below start_threshold")
    await st.db.execute(
        "INSERT INTO app_settings (key, value, updated_at) VALUES ('vad', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (json.dumps(cfg), datetime.now(timezone.utc).isoformat()),
    )
    st.vad_cfg = cfg
    return cfg


@router.get("/llm-loaded")
async def llm_loaded(request: Request) -> dict:
    """Which language models the providers say are resident right now (ADR-067).

    Every byte figure is the provider's own (Ollama /api/ps size_vram). A
    provider that cannot answer is listed with the reason, not as an empty list
    that would read like "nothing loaded". This is the read half of the
    "free the VRAM" control, kept separate so the UI can show the state it is
    acting on.
    """
    return {"providers": await loaded_by_provider(request.app.state.registry)}


class UnloadBody(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    config_id: str | None = Field(default=None, max_length=64)


@router.post("/llm-unload")
async def llm_unload(request: Request, body: UnloadBody) -> dict:
    """Ask a provider to let go of a resident model, then re-read what it says.

    model omitted = every model that provider reports as loaded; config_id
    omitted = every provider that can be asked at all. The response counts the
    memory before and after from the provider's numbers and names anything still
    resident. It does not, and cannot, keep the model from loading again on the
    next reply — the note in the payload says that.
    """
    try:
        return await unload_models(request.app.state.registry,
                                   model=body.model, config_id=body.config_id)
    except UnknownProvider as exc:
        # KeyError's str() wraps the message in quotes, so take the message itself
        raise HTTPException(404, exc.args[0] if exc.args else "unknown provider configuration") from exc


@router.get("/metrics/turns")
async def recent_turn_metrics(request: Request, limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    """Most recent turns from the metrics table, pivoted one row per turn."""
    rows = await request.app.state.db.fetchall(
        """
        SELECT session_id, turn_id, MIN(ts) AS ts,
               MAX(CASE WHEN name = 'ttft_ms' THEN value_ms END) AS ttft_ms,
               MAX(CASE WHEN name = 'duration_ms' THEN value_ms END) AS duration_ms,
               MAX(CASE WHEN name = 'chars' THEN value_ms END) AS chars
        FROM metrics
        GROUP BY session_id, turn_id
        ORDER BY MAX(id) DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [dict(r) for r in rows]


@router.get("/failures")
async def recent_failures(limit: int = Query(25, ge=1, le=100)) -> dict:
    """The provider failures this process still remembers (ADR-085).

    Answers the question the call page cannot once the call is over: "something
    stopped working an hour ago -- what was it?" Each entry carries the stage that
    died (``llm`` / ``stt`` / ``tts``, or ``turn`` when an unexpected exception ended
    a reply and the app genuinely does not know which provider was involved) and the
    exact sentence that client was shown, which ``app/providers/failures.py`` built
    from the exception class -- so no provider address, port or key can be sitting in
    this list.

    Stated limits, because the honest ones matter here: this is **in memory**, capped
    at ``failurelog.MAX_REMEMBERED`` entries, cleared by a restart, and never written
    to disk. ``dropped`` says how many older failures have already fallen out.
    """
    return {"failures": failurelog.recent(limit), **failurelog.summary(),
            "note": "in memory only: a restart clears this, and the log behind the "
                    "Logs page holds the matching line for each one, with the "
                    "traceback where there was one"}


@router.get("/hardware")
async def hardware_status(request: Request) -> dict:
    """What this machine can run: detected numbers, sizing arithmetic, advice.

    Detection only from what answers (ADR-045): every number names the source
    that produced it, and a number nothing produced stays unknown. The sizing
    lines are arithmetic on those numbers and carry "estimate": true; nothing
    here times anything, so no speed is claimed. dxdiag writes its own report
    into a file, which takes a couple of seconds on a Windows box — the UI
    caches the answer.
    """
    from ..core.hardware import report
    return await report()
