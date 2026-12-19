"""Turn orchestrator v0 (Phase 2): text-in → LLM stream → event stream.

Design invariants enforced here:
- generation-ID checked at EVERY stage boundary (ADR-004): before provider call,
  per streamed item, and on completion.
- Only one live assistant turn per session: starting a new turn interrupts the old one.
- Provider streams are closed (aclose) when work is invalidated.
- Audio in/out arrives in Phases 3-4; this is the same pipeline minus audio edges.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid

from ..events.bus import EventBus
from ..events.schemas import EventType, make_event
from ..providers.failures import human_cause, scrub_secrets
from ..providers.llm.ollama import ProviderError
from ..providers.llm.toolcall import (assistant_turn, call_arguments, call_id,
                                      call_name, normalize_call, tool_turn)
from . import confirm
from . import expressive
from . import failurelog
from . import haconn
from . import ha_tools
from .sessions import Session
from .profiles import ProfileManager

log = logging.getLogger("locfinch.orchestrator")

MAX_TOOL_ROUNDS = 3  # per turn; runaway tool loops stop with finish_reason "tool_loop_limit"


class TurnOrchestrator:
    def __init__(self, profiles: ProfileManager, bus: EventBus, registry, *, db=None, state=None) -> None:
        self._profiles = profiles
        self._bus = bus
        self._registry = registry
        self._db = db
        self._state = state  # app.state for HA access (tools run against app.state.ha)
        self._tasks: dict[str, asyncio.Task] = {}          # session_id -> turn task
        self._history: dict[str, list[dict]] = {}          # session_id -> messages
        self._cancel_reason: dict[str, str] = {}           # session_id -> interrupt reason
        # Turn-task bookkeeping is in _tasks; the best-effort audit write spawned by
        # _persist_latency needs a home too. asyncio only keeps a weak-ish reference to
        # a task it scheduled for you, so a create_task() nobody holds can be collected
        # before it finishes — a lost metrics row that looks like the app forgot.
        self._audit_tasks: set[asyncio.Task] = set()

    # -- entry points ----------------------------------------------------------
    def start_turn(self, session: Session, text: str) -> tuple[str, int]:
        """Interrupt any live turn, then start a new one. Returns (turn_id, generation_id)."""
        self.interrupt(session, reason="superseded")
        turn_id, gen = session.begin_turn()
        task = asyncio.create_task(self._run(session, turn_id, gen, text))
        self._tasks[session.id] = task
        return turn_id, gen

    def interrupt(self, session: Session, *, reason: str = "user") -> int:
        """Invalidate the live generation. The cancelled task publishes the
        ASSISTANT_INTERRUPTED event (single source); no live task -> no event."""
        gen = session.invalidate()
        task = self._tasks.pop(session.id, None)
        if task and not task.done():
            self._cancel_reason[session.id] = reason
            task.cancel()
        return gen

    def has_live_turn(self, session_id: str) -> bool:
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    def _flush_pending(self, session: Session) -> None:
        """Start the answer for sentences queued on session.pending_user (heard
        while a turn was live). Called ONLY from the tail of a completing turn
        task: it must not interrupt() — that would cancel the completing task
        itself; begin_turn alone bumps the generation and the completing task
        returns right after, so nothing observes the mid-flip state."""
        pend = session.pending_user.strip()
        if not pend:
            return
        session.pending_user = ""
        turn_id, gen = session.begin_turn()
        log.info("queued speech %r answered next (session %s)", pend[:60], session.id)
        task = asyncio.create_task(self._run(session, turn_id, gen, pend))
        self._tasks[session.id] = task

    def cancel_session(self, session_id: str) -> None:
        task = self._tasks.pop(session_id, None)
        if task and not task.done():
            task.cancel()
        self._history.pop(session_id, None)

    def cancel_session_all(self) -> None:
        for sid in list(self._tasks):
            self.cancel_session(sid)

    def _persist_latency(self, session_id: str, turn_id: str, payload: dict) -> None:
        """Best-effort write of turn metrics to the metrics table (audit).
        Runs as an independent task so a cancelled turn task can still persist."""
        if self._db is None:
            return

        async def write() -> None:
            try:
                from ..events.schemas import utcnow

                ts = utcnow().isoformat()
                rows = [
                    ("ttft_ms", payload.get("ttft_ms")),
                    ("duration_ms", payload.get("duration_ms")),
                    ("chars", payload.get("chars")),
                ]
                for name, val in rows:
                    if val is not None:
                        await self._db.execute(
                            "INSERT INTO metrics (session_id, turn_id, name, value_ms, ts)"
                            " VALUES (?, ?, ?, ?, ?)",
                            (session_id, turn_id, name, float(val), ts),
                        )
            except Exception as exc:  # audit writes must never break a turn
                log.warning("metrics persist failed for turn %s: %r", turn_id, exc)

        task = asyncio.create_task(write())
        self._audit_tasks.add(task)
        task.add_done_callback(self._audit_tasks.discard)

    async def drain_audit_writes(self, timeout: float = 2.0) -> int:
        """Wait for the pending best-effort metric writes (bounded), so a turn that
        finished a moment before shutdown still reaches the metrics table instead of
        being cut off by the database closing. Returns how many were waited on; a
        write that outlives the timeout is logged and left, as it always was.
        """
        pending = [t for t in tuple(self._audit_tasks) if not t.done()]
        if not pending:
            return 0
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout)
        except asyncio.TimeoutError:
            log.warning("%d turn metric write(s) still running after %.1fs at shutdown",
                        len([t for t in pending if not t.done()]), timeout)
        return len(pending)

    # -- tool gating -------------------------------------------------------------
    async def _maybe_tools(self, provider, model: str,
                           allowed_entities: list[str] | None = None,
                           confirm_entities: list[str] | None = None) -> list[dict] | None:
        """HA tools only if HA is configured AND the model itself reports 'tools'.
        Capabilities are never assumed from the model name. allowed_entities is the
        session's per-profile action narrowing (empty = domains only)."""
        ha = getattr(self._state, "ha", None) if self._state is not None else None
        if ha is None:
            return None
        caps_fn = getattr(provider, "model_capabilities", None)
        if caps_fn is None:
            return None
        try:
            caps = await caps_fn(model)
        except Exception as exc:  # honest degrade: no tools this turn
            log.warning("capability probe failed for %s: %r — tools disabled this turn", model, exc)
            return None
        if "tools" not in caps:
            return None
        return ha_tools.schemas(self._ha_domains(),
                                allowed_entities or None, confirm_entities or None)

    def _ha_domains(self) -> list[str]:
        """The device domains in force **now**: the saved Integrations-page list when one
        exists, otherwise the environment list (ADR-094). Read per turn rather than
        cached, so a domain removed on that page stops being offered on the next turn and
        a pending confirmation against it is refused by the same re-check in ADR-069."""
        if self._state is None:
            return []
        return list(haconn.of(self._state).domains)

    # -- model selection ---------------------------------------------------------
    async def _resolve_model(self, sel, provider) -> str:
        """Precedence: the profile's own model > LF_LLM_MODEL > the selected card's
        model > the first model listed.

        The last step is a guess, not a setting: it follows whatever order the provider
        happens to list (Ollama lists by modified_at, so pulling a new model silently
        changed the default mid-week). A profile that names a model is unaffected;
        LF_LLM_MODEL is what stops the guess, and it is read per turn so a config
        change needs no session restart. An unknown name is NOT quietly replaced — it
        reaches the provider and fails there with an honest error event.
        """
        if sel.model:
            return sel.model
        configured = getattr(getattr(self._state, "settings", None), "llm_model", "")
        if configured:
            return configured
        card = getattr(self._state, "selected_llm", None) if self._state is not None else None
        if card is provider:
            named = getattr(card, "default_model", "")
            if named:
                return named  # the in-app default card named a model: not a guess
        if "model_discovery" in {str(c) for c in provider.capabilities}:
            models = await provider.list_models()
            if not models:
                raise ProviderError("no models available; pull one from the Providers page")
            return models[0].id
        raise ProviderError("no model selected: the profile names none and LF_LLM_MODEL is unset")

    # -- turn body ---------------------------------------------------------------
    async def _run(self, session: Session, turn_id: str, gen: int, text: str) -> None:
        t0 = time.monotonic()
        ttft_ms: int | None = None
        parts: list[str] = []
        held = ""  # marker prefix split across deltas (ADR-036)
        shown_space = False  # did the last displayed delta end in a space?
        try:
            if not session.is_current(gen):
                return
            profile = await self._profiles.get(session.profile_id)
            if profile is None:
                raise ProviderError(f"profile {session.profile_id} no longer exists")
            sel = profile.doc.llm
            provider = self._registry.get_llm(sel.provider)
            if provider is None and self._registry.get_llm("ollama") is not None:
                # Honest fallback, logged, but ONLY for a name that looks like a
                # saved in-app configuration ('pcfg-...') deleted meanwhile: the
                # environment Ollama bootstrapped at startup answers instead of
                # dead-ending every turn. A nonsense name stays an honest error —
                # inventing an engine for a typo'd profile would be a lie.
                if sel.provider.startswith("pcfg-"):
                    log.warning("profile names deleted LLM config %s — using the bootstrap Ollama",
                                sel.provider)
                    provider = self._registry.get_llm("ollama")
            if provider is None:
                raise ProviderError(f"unknown LLM provider '{sel.provider}'")
            # An in-app category default (a selected card) answers with its own
            # address and model — same 'selected means default' semantics as the
            # STT/TTS state attrs. A profile naming a saved configuration id
            # explicitly wins; naming a bootstrap provider does not.
            card = getattr(self._state, "selected_llm", None) if self._state is not None else None
            if card is not None and sel.provider in ("mock_llm", "ollama"):
                provider = card
            model = await self._resolve_model(sel, provider)
            self._bus.publish(make_event(
                EventType.ASSISTANT_THINKING, session.id,
                turn_id=turn_id, generation_id=gen, payload={"model": model},
            ))
            history = self._history.setdefault(session.id, [])
            history.append({"role": "user", "content": text})
            gset = getattr(self._state, "settings", None)
            sp_cfg = getattr(self._state, "speech_cfg", None) or {}
            style_block = expressive.style_prompt(
                sp_cfg.get("style") or getattr(gset, "speech_style", "natural"),
                sp_cfg.get("custom", getattr(gset, "speech_custom", "")))
            messages = [{"role": "system",
                        "content": f"{profile.doc.system_prompt}\n\n{style_block}"},
                        *history]
            self._bus.publish(make_event(
                EventType.ASSISTANT_RESPONSE_STARTED, session.id,
                turn_id=turn_id, generation_id=gen, payload={"model": model},
            ))
            tools = await self._maybe_tools(provider, model, session.ha_allowed_entities,
                                            session.ha_confirm_entities)
            rounds = 0
            saw_done = False
            tool_loop_limit = False
            while True:
                it = provider.generate(messages, model=model, settings=sel.settings, tools=tools)
                round_tools: list[dict] = []
                async for item in it:
                    if not session.is_current(gen):
                        await it.aclose()
                        return
                    if "text" in item:
                        if ttft_ms is None:
                            ttft_ms = round((time.monotonic() - t0) * 1000)
                        # speech markers ({laugh} etc., ADR-036) are normalized
                        # once; deltas split mid-marker are held until complete
                        merged = held + item["text"]
                        safe, held = expressive.split_partial(
                            expressive.normalize(merged))
                        if not safe:
                            continue
                        parts.append(safe)
                        # Display text keeps the spaces the model wrote (a strip
                        # here glued "Hello" onto " there" — review P1), except
                        # for one duplicate at a fragment boundary, which only a
                        # marker split across two deltas can create.
                        shown = expressive.display_fragment(safe)
                        if shown:
                            if shown_space and shown[0] in " \t":
                                shown = shown[1:]
                            shown_space = shown[-1] in " \t"
                        self._bus.publish(make_event(
                            EventType.ASSISTANT_TEXT_DELTA, session.id,
                            turn_id=turn_id, generation_id=gen,
                            payload={"text": shown,
                                     "speech": safe},
                        ))
                    elif "tool_call" in item:
                        # Read once, into the canonical shape (providers/llm/toolcall.py),
                        # so the guard below, the history this turn replays and the
                        # adapter's own wire format all see the same call. Adapters used
                        # to hand over whatever their wire format produced, and a flat
                        # {"name", "arguments"} pair arrived here as an empty name.
                        round_tools.append(normalize_call(item["tool_call"]))
                    elif item.get("done"):
                        saw_done = True
                if not round_tools:
                    break
                if tools is None or rounds >= MAX_TOOL_ROUNDS:
                    # honest stop: model kept calling tools; do not execute more
                    tool_loop_limit = True
                    break
                rounds += 1
                assistant_msg = assistant_turn(round_tools)
                messages.append(assistant_msg)
                history.append(assistant_msg)
                ha = getattr(self._state, "ha", None) if self._state is not None else None
                allowed = self._ha_domains()
                for tc in round_tools:
                    name = call_name(tc)
                    args = call_arguments(tc)
                    # One normalized reading of the call. The confirmation gate below,
                    # the text the user is shown, and the payload that would run all come
                    # from this same Action, so a model cannot present one target and get
                    # another one executed (ADR-069).
                    action = ha_tools.normalize(name, args, allowed,
                                                session.ha_allowed_entities)
                    self._bus.publish(make_event(
                        EventType.TOOL_CALL_STARTED, session.id,
                        turn_id=turn_id, generation_id=gen,
                        payload={"name": name, "args": action.args_view(),
                                 "action": action.describe()},
                    ))
                    confirm_note = None
                    if (ha is not None and session.ha_confirm_entities
                            and ha_tools.needs_confirm(action, session.ha_confirm_entities)):
                        confirm.prune(session)
                        if len(session.pending_confirms) >= confirm.MAX_PENDING:
                            result = ("denied: too many pending confirmations — "
                                      "ask the user to resolve them first")
                        else:
                            cid = f"cf-{uuid.uuid4().hex[:12]}"
                            session.pending_confirms[cid] = {
                                "id": cid, "name": name, "args": action.args_view(),
                                "action": action.to_dict(),
                                "fingerprint": action.fingerprint(),
                                "turn_id": turn_id, "generation": gen,
                                "created_at": time.time()}
                            self._bus.publish(make_event(
                                EventType.TOOL_CONFIRM_REQUIRED, session.id,
                                turn_id=turn_id, generation_id=gen,
                                payload={"confirm_id": cid, "name": name,
                                         "args": action.args_view(),
                                         "action": action.describe(),
                                         "fingerprint": action.fingerprint(),
                                         "expires_in_s": confirm.CONFIRM_TTL_S},
                            ))
                            confirm_note = cid
                            log.info("confirmation parked: session=%s %s [%s] confirm_id=%s "
                                     "gen=%d", session.id, name, action.describe(), cid, gen)
                            result = (f"confirmation required: {name} was NOT executed; the user must "
                                      f"approve it in the UI (confirm_id {cid}, expires in "
                                      f"{confirm.CONFIRM_TTL_S} s). Ask the user to approve or deny; "
                                      "never claim it happened.")
                    if confirm_note is None:
                        result = (await ha_tools.execute(ha, action)
                                  if ha is not None else "denied: Home Assistant is not configured")
                    if not session.is_current(gen):
                        return
                    ok = not result.startswith(("denied:", "home assistant error:",
                                                "tool execution failed:", "confirmation required:"))
                    self._bus.publish(make_event(
                        EventType.TOOL_CALL_COMPLETED, session.id,
                        turn_id=turn_id, generation_id=gen,
                        payload={"name": name, "ok": ok, "result": result[:300]},
                    ))
                    tool_msg = tool_turn(name, result, id_=call_id(tc))
                    messages.append(tool_msg)
                    history.append(tool_msg)
            full = "".join(parts) + held
            # history keeps brace markers (not the internal placeholders) so the
            # model sees its own marker style on later turns; the UI sees clean
            # text only
            history.append({"role": "assistant", "content": expressive.to_braces(full)})
            max_msgs = profile.doc.history.max_turns * 2
            if len(history) > max_msgs:
                del history[: len(history) - max_msgs]
            if session.is_current(gen):
                reason = "tool_loop_limit" if tool_loop_limit else ("stop" if saw_done else "truncated")
                clean = expressive.sanitized(full)
                self._bus.publish(make_event(
                    EventType.ASSISTANT_RESPONSE_COMPLETED, session.id,
                    turn_id=turn_id, generation_id=gen,
                    payload={"text": clean, "finish_reason": reason},
                ))
                lat = {
                    "ttft_ms": ttft_ms if ttft_ms is not None else round((time.monotonic() - t0) * 1000),
                    "duration_ms": round((time.monotonic() - t0) * 1000),
                    "chars": len(clean),
                    "interrupted": False,
                }
                self._bus.publish(make_event(
                    EventType.METRICS_LATENCY, session.id,
                    turn_id=turn_id, generation_id=gen, payload=lat,
                ))
                self._persist_latency(session.id, turn_id, lat)
                # spoken sentences heard while this turn was live get their own
                # answer once the answer just finished (queue flush; starts the
                # next turn WITHOUT interrupting this completing task)
                self._flush_pending(session)
        except asyncio.CancelledError:
            # interruption: generation already bumped by interrupt(); note it for the UI
            reason = self._cancel_reason.pop(session.id, "turn_cancelled")
            self._bus.publish(make_event(
                EventType.ASSISTANT_INTERRUPTED, session.id,
                turn_id=turn_id, generation_id=session.generation,
                payload={"reason": reason},
            ))
            lat = {
                "ttft_ms": ttft_ms,
                "duration_ms": round((time.monotonic() - t0) * 1000),
                "chars": len("".join(parts)),
                "interrupted": True,
                "reason": reason,
            }
            self._bus.publish(make_event(
                EventType.METRICS_LATENCY, session.id,
                turn_id=turn_id, generation_id=session.generation, payload=lat,
            ))
            self._persist_latency(session.id, turn_id, lat)
        except ProviderError as exc:
            log.warning("provider error in turn %s: %s", turn_id, exc)
            # scrub_secrets is the net, not the primary line: an adapter writes its
            # ProviderError from human_cause / exception_label / provider_body
            # (app/providers/failures.py, ADR-096), which cannot carry a key. But a
            # ProviderError is also raised by code that has not passed that test yet,
            # and this exact text is what the browser and the Diagnostics ring show —
            # so anything credential-shaped is stripped on the way out.
            message = scrub_secrets(str(exc))
            self._bus.publish(make_event(
                EventType.ASSISTANT_ERROR, session.id,
                turn_id=turn_id, generation_id=session.generation,
                payload={"code": "provider_error", "message": message},
            ))
            self._bus.publish(make_event(
                EventType.PROVIDER_ERROR, session.id,
                generation_id=session.generation,
                # `stage` says which part of the pipeline died, so a client can
                # retract this complaint when that stage works again (ADR-079).
                payload={"message": message, "stage": "llm"},
            ))
            # Kept for the Diagnostics page: which stage died, in the same words the
            # client was given, after the call itself is finished (ADR-085). The
            # adapter's own sentence travels here because ProviderError text is
            # written by the adapters and pinned by tests, never copied from a
            # transport exception (ADR-083).
            failurelog.record(kind="provider.error", stage="llm",
                              session_id=session.id, message=message)
        except Exception as exc:  # noqa: BLE001 - a turn may not die in silence
            # Measured on a live box: a connection refused by a language model that
            # was not running escaped as raw httpx.ConnectError, the task ended with
            # "Task exception was never retrieved", and the person was left looking at
            # "thinking" with nothing to explain it. The adapters now report their own
            # transport failures as ProviderError; this is the net underneath, keeping
            # the full traceback where an operator can read it and putting only a
            # cause written from the exception's CLASS on screen -- an unexpected
            # exception's own text can carry a URL or a key, and events travel to
            # the browser (app/providers/failures.py, ADR-083).
            # No latency metric is written for a failed turn: the ProviderError path
            # does not write one either, and a duration for a reply that never
            # happened would distort what Diagnostics averages.
            log.exception("unhandled failure in turn %s", turn_id)
            msg = (f"the reply stopped unexpectedly "
                   f"({exc.__class__.__name__}); the detail is in the log")
            self._bus.publish(make_event(
                EventType.ASSISTANT_ERROR, session.id,
                turn_id=turn_id, generation_id=session.generation,
                payload={"code": "turn_failed", "message": msg},
            ))
            # stage "turn", not a guess at which provider was involved: this net
            # catches anything inside a turn, and naming a stage here would be a
            # claim the code cannot support (ADR-085).
            failurelog.record(kind="assistant.error", stage="turn",
                              session_id=session.id, message=msg)
        finally:
            if self._tasks.get(session.id) is asyncio.current_task():
                self._tasks.pop(session.id, None)
