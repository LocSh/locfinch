"""In-process per-session event bus with bounded subscriber queues (drop-oldest)."""
from __future__ import annotations

import asyncio
from collections import defaultdict

from .schemas import Event

SUBSCRIBER_QUEUE_MAXSIZE = 1000


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[asyncio.Queue[Event]]] = defaultdict(list)
        self.dropped_count = 0

    def subscribe(self, session_id: str) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAXSIZE)
        self._subs[session_id].append(q)
        return q

    def unsubscribe(self, session_id: str, q: asyncio.Queue[Event]) -> None:
        try:
            self._subs[session_id].remove(q)
        except ValueError:
            pass
        if not self._subs.get(session_id):
            self._subs.pop(session_id, None)

    def publish(self, event: Event) -> None:
        """Non-blocking fan-out. On a full queue, drop the oldest event (stale first)."""
        for q in list(self._subs.get(event.session_id, ())):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    self.dropped_count += 1
                except asyncio.QueueEmpty:  # pragma: no cover - race only
                    pass
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:  # pragma: no cover - race only
                    self.dropped_count += 1
