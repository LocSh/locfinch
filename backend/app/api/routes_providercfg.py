"""Provider configuration CRUD: Speech-to-Text / Language Models / Text-to-Speech.

Every category can hold several saved configurations, one of which is the
category default. A credential entered here is encrypted before it is stored and
is never echoed back by a read route (only "has_credentials": true). Tests here
run the adapters' real probes, so "Connected" means something was actually
transcribed/synthesized/generated — not merely that a URL answered.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .auth import require_admin
from ..core.providercfg import ProviderConfigDoc, ProviderConfig, SPEC, spec_payload
from ..providers.failures import scrub_secrets

log = logging.getLogger("locfinch.providers")
router = APIRouter(dependencies=[Depends(require_admin)])

FIELDS = ("endpoint", "model", "voice", "voice_dir", "language", "speed",
          "compute_type", "tools",
          "vad_filter", "no_speech_threshold", "log_prob_threshold",
          "beam_size", "min_segment_duration_s", "cpu_threads",
          # goldfinch render dials; only its spec offers them (ADR-042)
          "steps", "seed", "pause")


def _public(cfg: ProviderConfig) -> dict:
    """What the app may show: configuration fields only, never secret material."""
    spec = SPEC[cfg.kind][cfg.doc.provider_type]
    return {
        "id": cfg.id, "kind": cfg.kind, "name": cfg.name,
        "provider_type": cfg.doc.provider_type,
        "label": spec["label"], "local": spec["local"],
        "fields": {k: v for k, v in cfg.doc.usable().items()},
        "has_credentials": cfg.has_credentials,
        "selected": cfg.selected,
        "last_test": cfg.last_test,
    }


def _kind(request: Request, kind: str) -> str:
    if kind not in ("stt", "llm", "tts"):
        raise HTTPException(404, f"unknown provider category: {kind}")
    return kind


class AddBody(BaseModel):
    provider_type: str
    name: str
    endpoint: str | None = None
    model: str | None = None
    voice: str | None = None
    voice_dir: str | None = None
    language: str | None = None
    speed: float | None = None
    compute_type: str | None = None
    tools: bool | None = None
    # faster-whisper tuning: same bounds as core.providercfg.ProviderConfigDoc, so
    # a card that dials the guard outside the sane range is refused, not stored
    vad_filter: bool | None = None
    no_speech_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    log_prob_threshold: float | None = Field(default=None, ge=-1.0, le=0.0)
    beam_size: int | None = Field(default=None, ge=1, le=10)
    min_segment_duration_s: float | None = Field(default=None, ge=0.05, le=5.0)
    cpu_threads: int | None = Field(default=None, ge=1, le=32)
    # goldfinch render dials: same bounds as core.providercfg.ProviderConfigDoc
    steps: int | None = Field(default=None, ge=1, le=50)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    pause: float | None = Field(default=None, ge=0.0, le=1.0)
    api_key: str | None = None


class EditBody(BaseModel):
    name: str | None = None
    endpoint: str | None = None
    model: str | None = None
    voice: str | None = None
    voice_dir: str | None = None
    language: str | None = None
    speed: float | None = None
    compute_type: str | None = None
    tools: bool | None = None
    vad_filter: bool | None = None
    no_speech_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    log_prob_threshold: float | None = Field(default=None, ge=-1.0, le=0.0)
    beam_size: int | None = Field(default=None, ge=1, le=10)
    min_segment_duration_s: float | None = Field(default=None, ge=0.05, le=5.0)
    cpu_threads: int | None = Field(default=None, ge=1, le=32)
    steps: int | None = Field(default=None, ge=1, le=50)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    pause: float | None = Field(default=None, ge=0.0, le=1.0)


class CredBody(BaseModel):
    api_key: str


class RevealBody(BaseModel):
    confirm: bool = False


@router.get("/providers/spec")
async def provider_spec(request: Request):
    """What can be configured, as the server sees it: per category the provider
    types with their label, whether they run locally, and which fields are
    required or optional, plus what a card prints about the product itself (its
    description, its own pages, the address its docs state, which adapter serves
    it). Each local option also carries the platforms its own installation page
    names and this machine's verdict on whether it could host it (ADR-053): the
    verdict is computed here so the wizard never decides it on its own. The UI
    builds its Add form from this so the two never drift apart; a field a local
    engine has no use for is simply not offered.
    """
    return spec_payload()


@router.get("/providers/configs")
async def list_configs(request: Request) -> dict:
    mgr = request.app.state.provider_cfg
    out: dict[str, list[dict]] = {}
    for kind in ("stt", "llm", "tts"):
        out[kind] = [_public(c) for c in await mgr.list(kind)]
    return out


@router.get("/providers/configs/{kind}/{config_id}")
async def get_config(kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    cfg = await request.app.state.provider_cfg.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    return _public(cfg)


@router.post("/providers/configs/{kind}", status_code=201)
async def add_config(body: AddBody, kind: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    fields = {k: getattr(body, k) for k in FIELDS}
    doc = ProviderConfigDoc(provider_type=body.provider_type, **fields)
    try:
        cfg = await mgr.create(kind, body.provider_type, body.name, doc, body.api_key)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await mgr.resync(request.app.state)
    if body.api_key:
        log.info("credential stored for %s/%s at creation", kind, cfg.id)
    return _public(cfg)


@router.put("/providers/configs/{kind}/{config_id}")
async def edit_config(body: EditBody, kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    fields = {k: getattr(body, k) for k in FIELDS if getattr(body, k) is not None}
    doc = ProviderConfigDoc(provider_type=cfg.doc.provider_type, **fields)
    try:
        updated = await mgr.update(cfg, doc, body.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await mgr.resync(request.app.state)
    return _public(updated)


@router.delete("/providers/configs/{kind}/{config_id}")
async def remove_config(kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    removed = await mgr.remove(cfg)
    await mgr.resync(request.app.state)
    return {"removed": removed, "id": config_id}


@router.post("/providers/configs/{kind}/{config_id}/duplicate", status_code=201)
async def duplicate_config(kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    copy = await mgr.duplicate(cfg)
    if copy is None:
        raise HTTPException(409, f"a configuration is already named {cfg.name} (copy)")
    return _public(copy)


@router.post("/providers/configs/{kind}/{config_id}/select")
async def select_config(kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    selected = await mgr.select(cfg)
    if selected is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    await mgr.resync(request.app.state)
    return _public(selected)


@router.put("/providers/configs/{kind}/{config_id}/credential")
async def set_credential(body: CredBody, kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    if not body.api_key:
        raise HTTPException(422, "an empty credential removes it: use the remove route")
    await mgr._put_secret(config_id, kind, body.api_key)
    await mgr.store(cfg.model_copy(update={"has_credentials": True}))
    await mgr._retire(config_id)  # next resolve rebuilds with the new key
    await mgr.resync(request.app.state)
    # The audit line names which configuration gained a credential — never the value.
    log.info("credential stored for %s/%s", kind, config_id)
    return {"has_credentials": True, "id": config_id}


@router.delete("/providers/configs/{kind}/{config_id}/credential")
async def remove_credential(kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    await mgr._drop_secret(config_id, kind)
    await mgr.store(cfg.model_copy(update={"has_credentials": False}))
    await mgr._retire(config_id)
    await mgr.resync(request.app.state)
    log.info("credential removed for %s/%s", kind, config_id)
    return {"has_credentials": False, "id": config_id}


@router.post("/providers/configs/{kind}/{config_id}/credential/reveal")
async def reveal_credential(body: RevealBody, kind: str, config_id: str,
                            request: Request, response: Response) -> dict:
    """One explicit reveal, for the moment a user must re-copy a value.

    Honest scope: the value travels to the browser for this response only; the
    app never caches provider credentials client-side, so the page clears it as
    soon as it is shown. Without confirm the value stays where it is.
    """
    kind = _kind(request, kind)
    if not body.confirm:
        raise HTTPException(400, "revealing a credential requires explicit confirmation")
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    value = await mgr._reveal(config_id, kind)
    if value is None:
        raise HTTPException(404, f"no credential set for {config_id}")
    # Belt against a browser or intermediary caching a response that holds a secret.
    response.headers["Cache-Control"] = "no-store"
    # Logged, never with the value: who was shown a credential is the part worth keeping.
    log.info("credential shown for %s/%s", kind, config_id)
    return {"value": value, "shown_once": True,
            "note": "shown for this response only; the app keeps no client-side copy"}


@router.post("/providers/configs/{kind}/{config_id}/test")
async def test_config(kind: str, config_id: str, request: Request) -> dict:
    kind = _kind(request, kind)
    mgr = request.app.state.provider_cfg
    cfg = await mgr.get(kind, config_id)
    if cfg is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    inst = await mgr._instance(cfg)
    if inst is None:
        report = {"ok": False, "detail": "this configuration cannot be built",
                  "latency_ms": None}
    else:
        try:
            found = await inst.test()
            report = {"ok": found.ok, "detail": found.detail, "latency_ms": found.latency_ms}
        except Exception as exc:
            # The exception's CLASS plus its scrubbed words, never its raw text: an
            # httpx failure prints the request URL there, and a card whose key sat in
            # that URL prints the key with it. This detail is stored (record_test) and
            # shown on the provider page (ADR-096).
            report = {"ok": False,
                      "detail": (f"connection test failed ({exc.__class__.__name__}): "
                                 f"{scrub_secrets(str(exc))}"),
                      "latency_ms": None}
    saved = await mgr.record_test(cfg, report)
    if saved is None:
        raise HTTPException(404, f"unknown provider configuration: {config_id}")
    return report
