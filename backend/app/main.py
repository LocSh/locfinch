"""FastAPI application factory. Run dev: uvicorn app.main:app --reload (from backend/)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi import Request, Response
from fastapi.middleware.cors import CORSMiddleware

from .api import routes_health, routes_profiles, routes_sessions, routes_providers, routes_turns, routes_webrtc, routes_ha
from .api import routes_providercfg, routes_logs
from .api.routes_installs import router as routes_installs
from .api.routes_system import load_vad_cfg, router as routes_system
from .api.routes_speech import load_speech_cfg, router as routes_speech
from .config import Settings, get_settings
from .core import haconn
from .core.profiles import ProfileManager
from .core.providercfg import ProviderConfigManager
from .core.installs import ServiceInstaller
from .core.orchestrator import TurnOrchestrator
from .core.reaper import REAP_INTERVAL_S, reap_loop
from .core.retention import sweep_once
from .core.sessions import SessionManager
from .db.database import Database
from .db.migrations import apply_migrations
from .events.bus import EventBus
from .providers.llm.mock import MockLLM
from .admin_token import AdminTokenUnreadable, posture_note, resolve_admin_token
from .providers.llm.ollama import OllamaLLM
from .providers.registry import ProviderRegistry
from .providers.stt import build_stt
from .providers.tts import build_tts
from .secrets import SecretStore
from .ws import control_router


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # basicConfig is a no-op once another handler exists (pytest, uvicorn), so pin
    # the level explicitly: the app's own INFO lines must always be emitted.
    logging.root.setLevel(getattr(logging, level.upper(), logging.INFO))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging(settings.log_level)
        routes_logs.attach()  # the ring behind GET /logs: records from here on
        log = logging.getLogger("locfinch")
        app.state.settings = settings
        data_dir = Path(settings.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        # ADR-070: an unset LF_ADMIN_TOKEN used to mean "admin API is open", while
        # docker-compose published the port on every interface — so a working box was an
        # open box, and the only record of that was a log line nobody reads. Now the
        # token is resolved for every route the same way (LF_ADMIN_TOKEN, then
        # data_dir/admin_token, then a generated one), before a single request is served.
        # Unauthenticated admin access still exists, but only if it was asked for.
        try:
            token, token_source = resolve_admin_token(settings)
        except AdminTokenUnreadable as exc:
            log.error("%s", exc)
            raise
        settings.admin_token = token
        app.state.admin_token_source = token_source
        note = posture_note(token_source, data_dir)
        if token_source in ("none", "generated"):
            log.warning("%s", note)  # both are postures the operator should notice
        else:
            log.info("%s", note)
        db = Database(settings.db_path or (data_dir / "locfinch.db"))
        await db.connect()
        applied = await apply_migrations(db)
        log.info("migrations applied: %s", applied)
        app.state.db = db
        app.state.bus = EventBus()
        app.state.secrets = SecretStore.from_config(settings.secret_key, data_dir)
        app.state.profiles = ProfileManager(db)
        await app.state.profiles.ensure_defaults()
        app.state.sessions = SessionManager(db, app.state.bus)
        app.state.vad_cfg = await load_vad_cfg(db)
        app.state.speech_cfg = await load_speech_cfg(db, settings)
        registry = ProviderRegistry()
        registry.register_llm(MockLLM())
        registry.register_llm(OllamaLLM(settings.ollama_base_url))
        app.state.registry = registry
        # Segment STT (not streaming): only built when explicitly configured.
        try:
            app.state.stt = build_stt(settings.stt_engine, settings.stt_model)
        except ValueError as exc:
            app.state.stt = None
            log.error("%s — STT disabled", exc)
        if app.state.stt:
            log.info("segment STT enabled: %s (%s)", app.state.stt.name, app.state.stt.model_id)
        # TTS (Phase 4 downlink): only built when explicitly configured; the
        # downlink track exists regardless but stays silent with no engine.
        try:
            app.state.tts = build_tts(settings.tts_engine, voice=settings.tts_voice,
                                      voice_dir=settings.tts_voice_dir
                                      or str(Path(settings.data_dir) / "tts-voices"),
                                      base_url=settings.tts_base_url,
                                      model=settings.tts_model)
        except ValueError as exc:
            app.state.tts = None
            log.error("%s — TTS disabled", exc)
        if app.state.tts:
            log.info("TTS enabled: %s", app.state.tts.name)
        # Provider configurations (first-class UI surface): saved STT/LLM/TTS
        # configurations take over the environment bootstrap above once selected,
        # so switching a default is a click, not a rebuild.
        app.state.provider_cfg = ProviderConfigManager(
            db, app.state.secrets, registry, app.state.sessions, settings)
        # One-click installs (the Install button): the app writes its own compose
        # file, starts ONE service, waits until that service answers, then saves
        # and defaults the card. Statuses come from the real probes (installs.py).
        app.state.install_jobs: dict = {}
        app.state.install_tasks: dict = {}
        app.state.installer = ServiceInstaller(app.state.provider_cfg, app.state, settings)
        await app.state.provider_cfg.resync(app.state)
        # Home Assistant (Phase 7): REST + WebSocket state_changed push. The connection
        # may come from the environment or from the Home & devices page (app_settings row
        # 'home_assistant'), and the saved row wins per field — ADR-094. The WS
        # subscriber task starts on first HA route use (lazy) to keep boot quiet.
        app.state.ha_saved = await haconn.read_saved(db, app.state.secrets)
        ha_cfg = haconn.of(app.state)
        app.state.ha = haconn.build_client(ha_cfg)
        haconn.log_startup(ha_cfg, settings)
        app.state.orchestrator = TurnOrchestrator(app.state.profiles, app.state.bus, registry, db=db, state=app.state)
        import asyncio as _asyncio
        app.state.loop = _asyncio.get_running_loop()
        app.state.pulls: dict = {}
        app.state.pull_tasks: dict = {}
        app.state.webrtc: dict = {}
        # ADR-074's rule in the voice path: the WebRTC orphan timers are tasks with a
        # ten-second sleep in them, and a task nobody kept can be collected mid-sleep —
        # which would leave a closed tab's microphone open with nothing scheduled to
        # shut it. The app holds the timers here and cancels them at shutdown.
        app.state.orphan_checks: set = set()
        # ADR-023: a session whose browser went away mid-call has nobody left to hang
        # up, so it is torn down on the same path as POST /sessions/{id}/close once it
        # has been abandoned for LF_SESSION_DISCONNECTED_TTL_S (0 = reaper disabled).
        if settings.session_disconnected_ttl_s > 0:
            app.state.reap_task = _asyncio.create_task(
                reap_loop(app.state, settings.session_disconnected_ttl_s))
            log.info("session reaper on: abandoned sessions close after %ss (sweep every %ss)",
                     settings.session_disconnected_ttl_s, REAP_INTERVAL_S)
        else:
            app.state.reap_task = None
            log.info("session reaper off (LF_SESSION_DISCONNECTED_TTL_S=0)")
        # ADR-059 (the maintainer's retention pick 2026-12-13): recording retention is a
        # cap on how MANY sessions keep their audio, not a byte quota. The cap has to
        # hold before the first call of this run too — recordings survive the process
        # that wrote them (ADR-018), so a machine that restarts after 40 sessions would
        # otherwise serve 40 sessions of WAVs to a page that offers 20. Nothing is swept
        # while a recorder is live (ADR-020's rail), and 0 means "keep everything": the
        # same sweep then says so instead of pretending a cap of zero deleted everything.
        retention = sweep_once(app.state)
        if retention["max_sessions"] > 0:
            log.info("recording retention on: the newest %d sessions keep their audio "
                     "(LF_RECORDING_MAX_SESSIONS=0 keeps all of it)", retention["max_sessions"])
        else:
            log.info("recording retention off: every session's WAVs stay until you delete them")
        if retention["removed"]:
            log.info("retention swept %d session recording(s) at start-up (%d bytes freed)",
                     len(retention["removed"]), retention["freed_bytes"])
        try:
            yield
        finally:
            if getattr(app.state, "reap_task", None):
                app.state.reap_task.cancel()
            for task in app.state.pull_tasks.values():
                task.cancel()
            for task in app.state.install_tasks.values():
                task.cancel()
            for task in list(app.state.orphan_checks):
                # Shutdown closes every peer connection a few lines below, so an
                # orphan timer still asleep must not be left to fire afterwards.
                task.cancel()
            for sid in list(app.state.webrtc):
                await routes_webrtc.close_webrtc(app.state, sid)
            app.state.orchestrator.cancel_session_all()
            # The last turn's metrics ride on a best-effort task; give it a moment to
            # land before the database closes, or the history loses a real turn.
            await app.state.orchestrator.drain_audit_writes()
            await app.state.provider_cfg.shutdown_all()
            if getattr(app.state, "stt", None):
                await app.state.stt.shutdown()
            if getattr(app.state, "tts", None):
                await app.state.tts.shutdown()
            if getattr(app.state, "ha", None):
                await app.state.ha.shutdown()
            await registry.shutdown()
            await db.close()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    api = "/api/v1"
    app.include_router(routes_health.router, prefix=api)
    app.include_router(routes_profiles.router, prefix=api)
    app.include_router(routes_sessions.router, prefix=api)
    app.include_router(routes_turns.router, prefix=api)
    app.include_router(routes_providers.router, prefix=api)
    app.include_router(routes_providercfg.router, prefix=api)
    app.include_router(routes_installs, prefix=api)
    app.include_router(routes_logs.router, prefix=api)
    app.include_router(routes_webrtc.router, prefix=api)
    app.include_router(routes_system, prefix=api)
    app.include_router(routes_speech, prefix=api)
    app.include_router(routes_ha.router, prefix=api)
    app.include_router(control_router)
    if settings.static_dir and Path(settings.static_dir).is_dir():
        from fastapi.staticfiles import StaticFiles

        # html=True keeps the SPA entry (index.html) reachable at "/"; the hashed
        # /assets/* files are content-named so they may cache far, but index.html
        # must not — a browser that cached the old entry would serve a stale app
        # after any frontend rebuild (observed: old bundle kept referencing pages
        # a redeploy had already replaced).
        async def static_index(request: Request):  # served fresh per visit
            data = (Path(settings.static_dir) / "index.html").read_bytes()
            return Response(
                content=data,
                media_type="text/html",
                headers={"Cache-Control": "no-cache, must-revalidate"},
            )

        app.get("/index.html", include_in_schema=False)(static_index)
        app.get("/", include_in_schema=False)(static_index)

        # ADR-057: the addresses the app's own menu names are typed-resolvable,
        # not only clickable. A past decision deliberately left typed deep
        # addresses as 404s ("click the menu"); a bookmark or a pasted link then
        # landed on nothing, which the maintainer keeps tripping into. The page lives
        # in the client's route table (frontend/src/App.tsx), so the server's job
        # here is only to hand back the app entry for those paths and let that
        # table pick the page - which also resolves the two renamed addresses
        # (/setup and the /home-assistant, /avatar aliases) through the client's
        # own Navigate rules. This list is not a second truth: test_page_addresses.py
        # diffs it against the route table in App.tsx, so a page cannot be added on
        # one side and stay broken on the other. Anything NOT named here still
        # answers 404 - the bundle is not asked to pretend an unknown address is a page.
        PAGE_ROUTES = (
            "/overview", "/setup", "/voice", "/conversations", "/inspector",
            "/assistants", "/providers", "/profiles", "/audio", "/speech",
            "/integrations", "/lab", "/personality", "/backup", "/diagnostics",
            "/logs", "/settings", "/troubles", "/access", "/home-assistant",
            "/avatar",
        )

        for route in PAGE_ROUTES:
            app.get(route, include_in_schema=False)(static_index)

        app.mount("/", StaticFiles(directory=str(settings.static_dir), html=True), name="static")
    return app


app = create_app()
