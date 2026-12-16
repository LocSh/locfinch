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
