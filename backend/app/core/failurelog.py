"""The provider failures this process still remembers (ADR-085).

ADR-079 made a dead provider arrive as an event, ADR-081 gave that event a stage and
ADR-083 gave it words a person can act on. All three only ever helped **during the
call that failed**: the event is published, the call page shows it, and then it is
gone. The question a maintainer actually asks afterwards -- "something broke an hour
ago, what was it?" -- had no answer in the product. The only trace was the log ring
behind the Logs page, where a provider failure is one line among everything else the
application logs, mixed with decode timings and auth events.

So the same sentence is kept here: a bounded ring of the last ``MAX_REMEMBERED``
provider failures, readable at ``GET /api/v1/system/failures`` and shown on the
Diagnostics page next to the turn-latency table.

Two limits stated plainly, because they are real:

* **In memory only.** Nothing is written to disk, and a restart empties the ring.
  The product does not yet have a durable event store, and inventing one for this
  question would be a bigger decision than the question deserves. The window is
  therefore "since the server last started, at most the last ``MAX_REMEMBERED``
  failures" -- and the response says so, rather than implying a history.
* **The text is the event's text.** Each entry stores exactly the string that was
  published to the browser, which ``app/providers/failures.py`` builds from the
  exception **class**. That is deliberate: it means this ring cannot become a second,
  less careful copy of the failure carrying a provider URL, port or key.

The ``stage`` field is the same vocabulary as ``provider.error`` (``llm`` / ``stt`` /
``tts``). The one exception is ``turn``, used for the net under a turn where an
unexpected exception ended a reply and the app genuinely does not know which provider
was involved -- guessing a stage here would be a claim this code cannot support.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone

MAX_REMEMBERED = 50

_RING: deque[dict] = deque(maxlen=MAX_REMEMBERED)
_total = 0  # every failure ever recorded, so the response can admit what fell out


def record(*, kind: str, stage: str, session_id: str | None, message: str) -> dict:
    """Keep one failure. Called from the same place that publishes the event, so the
    ring cannot drift out of step with what a client was told.

    ``kind`` is the event type name (``provider.error`` / ``assistant.error``) and
    ``stage`` is ``llm`` / ``stt`` / ``tts`` / ``turn``.
    """
    global _total
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "stage": stage,
        "session_id": session_id,
        "message": message,
    }
    _RING.append(entry)
    _total += 1
    return entry


def recent(limit: int = 25) -> list[dict]:
    """Newest first, at most ``limit`` entries."""
    return list(_RING)[::-1][:limit]


def oldest_ts() -> str | None:
    """Timestamp of the oldest entry still held, or ``None`` when nothing has failed
    since the process started."""
    return _RING[0]["ts"] if _RING else None


def summary() -> dict:
    """How much of the window is actually here. ``dropped`` is the honest part: once
    more than ``MAX_REMEMBERED`` failures have happened, the oldest ones are gone, and
    a page that showed only the survivors would look like a complete history."""
    return {"remembered": len(_RING), "dropped": max(0, _total - len(_RING)),
            "capacity": MAX_REMEMBERED, "window_start": oldest_ts()}


def reset() -> None:
    """Empty the ring. For tests only; nothing in the app calls this."""
    global _total
    _RING.clear()
    _total = 0
