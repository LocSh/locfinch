"""Home Assistant client (Phase 7: REST + WebSocket pushed state).

Scope, honestly stated: HA REST (GET /api/, GET /api/states,
POST /api/services/...) plus the HA WebSocket API (/api/websocket) subscribed to
state_changed events. The WS subscription keeps an in-memory entity cache that
the admin UI serves from, so states shown are pushed by HA — not polled. If the
WS link is down we fall back to point-in-time REST reads and say so. The token
is never returned by any API route and never logged.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from typing import Any

import httpx
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import WebSocketException

log = logging.getLogger("locfinch.ha")

ENTITY_ID_RE_OK_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_.-")
_MAX_READ_BACK = 8  # read_back() verifies the targets a call named; more than this is a sweep, not a call


class HAError(Exception):
    """Mapped Home Assistant failure, safe to surface to the admin UI."""

    def __init__(self, status: int | None, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class HAClient:
    def __init__(self, base_url: str, token: str,
                 http_client: httpx.AsyncClient | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._own_client = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=8.0)
        # WebSocket state_changed subscription (push) — optional, falls back to REST.
        self.cache: dict[str, dict] = {}          # entity_id -> {"state", "attributes"}
        self.watch_connected = False
        self.watch_since: str | None = None
        self._watch_task: asyncio.Task | None = None
        self._watch_stop = False
        self.watch_enabled = True  # tests set this False for pure-cache route checks

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"}

    async def close(self) -> None:
        if self._own_client:
            await self._http.aclose()

    async def ping(self) -> dict:
        """Unauthenticated root of the HA API — proves the URL is an HA instance."""
        try:
            r = await self._http.get(f"{self.base_url}/api/", headers=self._headers())
        except httpx.HTTPError as exc:
            raise HAError(None, f"cannot reach Home Assistant at {self.base_url}: {exc.__class__.__name__}") from exc
        if r.status_code == 401:
            raise HAError(401, "Home Assistant rejected the token (401)")
        if r.status_code >= 400:
            raise HAError(r.status_code, f"Home Assistant returned HTTP {r.status_code}")
        return r.json()

    async def probe(self) -> dict[str, Any]:
        """What a connection test can honestly prove, in three separate answers.

        ``GET /api/`` proves the **address** and nothing about the token — a test that
        stops there is the kind of "it connected" claim `SECURITY.md` already refuses for
        providers. It is not reliable as an unauthenticated endpoint though: the maintainer's
        real instance answers ``401`` there when the credentials are wrong or absent, so a
        refusal is treated as **the address answering** and the token is proven separately
        by an authenticated read, which also yields how much that token can see. Only a
        non-Home Assistant answer (a 404 from a printer's web UI, a proxy error page) or a
        transport failure counts as an address failure. ``stage`` says which part failed:
        ``url``, ``auth``, or ``ok``.
        """
        out: dict[str, Any] = {"reachable": False, "token_ok": False, "entities": None,
                               "stage": "url", "api_message": "", "error": ""}
        try:
            r = await self._http.get(f"{self.base_url}/api/", headers=self._headers())
        except httpx.HTTPError as exc:
            out["error"] = f"cannot reach Home Assistant at {self.base_url}: {exc.__class__.__name__}"
            return out
        if r.status_code >= 400 and r.status_code not in (401, 403):
            out["error"] = (f"{self.base_url}/api/ answered HTTP {r.status_code} — that address is "
                            "not answering as Home Assistant")
            return out
        out["reachable"] = True
        try:
            body = r.json()
            if isinstance(body, dict):
                out["api_message"] = str(body.get("message", ""))
        except (ValueError, AttributeError):
            pass
        out["stage"] = "auth"
        try:
            r2 = await self._http.get(f"{self.base_url}/api/states", headers=self._headers())
        except httpx.HTTPError as exc:
            out["error"] = f"the instance answered but reading its entities failed: {exc.__class__.__name__}"
            return out
        if r2.status_code == 401:
            out["error"] = ("Home Assistant rejected this token (401). A long-lived access token is "
                            "made under your profile → Security; an expired or revoked one fails here.")
            return out
        if r2.status_code >= 400:
            out["error"] = f"reading the entity list returned HTTP {r2.status_code}"
            return out
        data = r2.json()
        out["entities"] = len(data) if isinstance(data, list) else None
        out["token_ok"] = True
        out["stage"] = "ok"
        return out

    async def get_states(self) -> list[dict]:
        try:
            r = await self._http.get(f"{self.base_url}/api/states", headers=self._headers())
        except httpx.HTTPError as exc:
            raise HAError(None, f"cannot reach Home Assistant at {self.base_url}: {exc.__class__.__name__}") from exc
        if r.status_code == 401:
            raise HAError(401, "Home Assistant rejected the token (401)")
        if r.status_code >= 400:
            raise HAError(r.status_code, f"Home Assistant returned HTTP {r.status_code}")
        data = r.json()
        if not isinstance(data, list):
            raise HAError(None, "unexpected response shape from /api/states")
        return data

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> list[dict]:
        url = f"{self.base_url}/api/services/{domain}/{service}"
        try:
            r = await self._http.post(url, json=data, headers=self._headers())
        except httpx.HTTPError as exc:
            raise HAError(None, f"cannot reach Home Assistant at {self.base_url}: {exc.__class__.__name__}") from exc
        if r.status_code == 401:
            raise HAError(401, "Home Assistant rejected the token (401)")
        if r.status_code >= 400:
            raise HAError(r.status_code, f"service call failed (HTTP {r.status_code}): {r.text[:200]}")
        result = r.json()
        return result if isinstance(result, list) else []

    async def get_state(self, entity_id: str) -> dict | None:
        """One entity, read from REST. Unknown entity (404) -> None.

        Kept separate from get_states() because a service call needs to verify the
        few entities it named, not to pull all 2000 again.
        """
        if not entity_id or not set(entity_id) <= ENTITY_ID_RE_OK_CHARS:
            raise HAError(None, f"refusing to read entity id {entity_id!r}")
        try:
            r = await self._http.get(f"{self.base_url}/api/states/{entity_id}", headers=self._headers())
        except httpx.HTTPError as exc:
            raise HAError(None, f"cannot reach Home Assistant at {self.base_url}: {exc.__class__.__name__}") from exc
        if r.status_code == 404:
            return None
        if r.status_code == 401:
            raise HAError(401, "Home Assistant rejected the token (401)")
        if r.status_code >= 400:
            raise HAError(r.status_code, f"Home Assistant returned HTTP {r.status_code}")
        data = r.json()
        return data if isinstance(data, dict) else None

    async def read_before(self, entity_ids) -> dict[str, str]:
        """The state the named entities are in **before** a call, best effort."""
        return await self._read_states(entity_ids, settle_s=0.0)

    async def read_back(self, entity_ids, *, settle_s: float = 0.6) -> dict[str, str]:
        """What state the named entities are in **now**, best effort.

        Why this exists: HA's REST service call replies with the list of states it
        chose to echo, and against a real instance that list is frequently EMPTY even
        though the call worked — measured on the maintainer's Home Assistant on
        2026-12-17, where ``light.turn_off`` on a real light returned an empty list
        while the light demonstrably went off (HA's own /api/states said ``off`` a
        second later). Reporting that echo count as the outcome told the model — and
        the log — "0 entity state(s)" about a change that had happened.

        The pushed cache is deliberately **not** used to answer this. It is only as
        fresh as HA's last push and carries no timestamp of its own, so a stale entry
        can differ from the pre-call state in either direction — which would let us
        tell the model "the light is now on" about a ``turn_off``. Correct beats cheap:
        one ``GET /api/states/<entity>`` per named target, bounded, never a second
        whole-instance dump. Never raises: an entity we cannot read is simply absent
        from the result, and callers must say so rather than guess.
        """
        return await self._read_states(entity_ids, settle_s=settle_s)

    async def _read_states(self, entity_ids, *, settle_s: float) -> dict[str, str]:
        out: dict[str, str] = {}
        ids = [e for e in entity_ids if e]
        if not ids:
            return out
        if settle_s > 0 and self.watch_connected:
            # A service call returns before every affected entity has landed; wait a
            # beat so the state we read back is the settled one and not the instant
            # the call happened to answer.
            await asyncio.sleep(settle_s)
        for eid in ids[:_MAX_READ_BACK]:
            try:
                s = await self.get_state(eid)
            except HAError as exc:
                log.info("ha state read of %s failed: %s", eid, exc.detail)
                continue
            if s is not None:
                out[eid] = str(s.get("state", ""))
        return out

    async def shutdown(self) -> None:
        await self.stop_watch()
        await self.close()

    # ---- WebSocket state_changed subscription (push) ----

    def ws_url(self) -> str:
        if self.base_url.startswith("https://"):
            return "wss://" + self.base_url[len("https://"):] + "/api/websocket"
        return "ws://" + self.base_url[len("http://"):] + "/api/websocket"

    def start_watch(self) -> None:
        """Spawn the background subscriber task (idempotent)."""
        if self.watch_enabled and self._watch_task is None:
            self._watch_stop = False
            self._watch_task = asyncio.create_task(self._watch_loop())

    async def stop_watch(self) -> None:
        self._watch_stop = True
        if self._watch_task is not None:
            self._watch_task.cancel()
            try:
                await self._watch_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - teardown
                pass
            self._watch_task = None
        self.watch_connected = False

    async def _prime_async(self) -> None:
        try:
            for s in await self.get_states():
                eid = str(s.get("entity_id", ""))
                if eid:
                    self.cache[eid] = {"state": str(s.get("state", "")),
                                       "attributes": s.get("attributes") or {}}
        except HAError as exc:
            log.warning("ha cache prime failed: %s", exc.detail)

    async def _watch_loop(self) -> None:
        backoff = 1.0
        while not self._watch_stop:
            try:
                async with ws_connect(self.ws_url(), open_timeout=8.0, max_size=None) as ws:
                    hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=8.0))
                    if hello.get("type") != "auth_required":
                        raise HAError(None, f"unexpected HA WS handshake: {hello.get('type')!r}")
                    await ws.send(json.dumps({"type": "auth", "access_token": self._token}))
                    auth = json.loads(await asyncio.wait_for(ws.recv(), timeout=8.0))
                    if auth.get("type") != "auth_ok":
                        raise HAError(401, "Home Assistant rejected the token on the WebSocket API")
                    await ws.send(json.dumps({"id": 1, "type": "subscribe_events",
                                              "event_type": "state_changed"}))
                    res = json.loads(await asyncio.wait_for(ws.recv(), timeout=8.0))
                    if res.get("type") != "result" or not res.get("success"):
                        raise HAError(None, "HA WebSocket subscribe_events failed")
                    self.watch_connected = True
                    self.watch_since = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                    backoff = 1.0
                    await self._prime_async()  # sequential: pushes arriving during the prime
                    # are buffered on the socket and win afterwards (no clobber race)
                    log.info("ha websocket subscribed to state_changed (%s)", self.ws_url())
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") != "event":
                            continue
                        ev = (msg.get("event") or {}).get("data") or {}
                        eid = str(ev.get("entity_id", ""))
                        new = ev.get("new_state")
                        if not eid:
                            continue
                        if new is None:
                            self.cache.pop(eid, None)
                        else:
                            self.cache[eid] = {"state": str(new.get("state", "")),
                                               "attributes": new.get("attributes") or {}}
            except asyncio.CancelledError:
                raise
            except (httpx.HTTPError, WebSocketException, OSError, ValueError,
                    HAError, asyncio.TimeoutError) as exc:
                log.warning("ha websocket link down (%s); retrying in %.0f s — UI falls back to REST",
                            exc.__class__.__name__, backoff)
            self.watch_connected = False
            if self._watch_stop:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
