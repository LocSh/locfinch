"""Session lifecycle + generation-ID model (ADR-004).

The control-socket pass (ADR-071) lives here rather than in a module of its own
because its lifetime is exactly a session's: mint it, use it once, and it is gone
with the session.
"""
from __future__ import annotations

import hmac
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from ..events.bus import EventBus
from ..events.schemas import EventType, make_event
from ..db.database import Database

VALID_STATUSES = ("created", "connected", "disconnected", "closed")

# A control-socket pass is for the connect that asked for it (ADR-071). Thirty
# seconds is long enough for a phone on a slow network to open the socket and short
# enough that a pass captured in a log is worthless by the time anyone reads it.
WS_TICKET_TTL_S = 30
# Minting is authenticated, so this cap guards against a runaway client rather than
# an attacker: a page that asks for a pass in a loop must not grow memory unbounded.
WS_MAX_TICKETS = 100


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ts(value) -> datetime | None:
    """Parse a stored timestamp; None when absent or unparsable (never raise)."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass
class Session:
    id: str
    profile_id: str
    status: str = "created"
    generation: int = 0
    ws_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    # What the control socket used to accept in its address (ADR-071). By default a
    # connect carries a single-use pass instead, so this value is not even put in the
    # create response; LF_WS_ALLOW_SESSION_TOKEN brings it back for a client that
    # cannot mint a pass.
    # Which control socket owns this session right now (ADR-071): a newer connect
    # takes over, and the socket it replaces must not run the disconnect
    # bookkeeping, which belongs to whoever holds the session now.
    ws_epoch: int = 0
    speak: bool = True  # voice replies via TTS downlink (in-memory only, per session)
    # The voice this session answers in (ADR-064). "" = whatever the default engine
    # was built with. In-memory only, like `speak`: the downlink reads it per
    # sentence, so changing it mid-conversation lands on the next sentence.
    tts_voice: str = ""
    pending_user: str = ""  # spoken sentences heard while a turn was still live
    # (queued, never dropped); flushed into the next turn once it completes.
    # Barge-in policy, snapshotted from the profile at session creation.
    interruption_mode: str = "smart"  # disabled|smart|aggressive
    smart_speech_ms: int = 400        # sustained VAD required before interrupting
    # Per-profile VAD overrides, snapshotted at creation (empty = all global).
    vad_override: dict = field(default_factory=dict)
    # Per-profile HA action allowlist (entity_ids / domain globs), snapshotted at
    # creation. Empty = every entity in the globally allowlisted domains.
    ha_allowed_entities: list[str] = field(default_factory=list)
    # Per-profile HA entities that need explicit user approval before acting
    # (same pattern syntax), snapshotted at creation.
    ha_confirm_entities: list[str] = field(default_factory=list)
    # confirm_id -> {id, name, args, turn_id, created_at} held for user approval.
    pending_confirms: dict = field(default_factory=dict)
    # generation of the last transcript that started an auto (hands-free) turn;
    # transcripts behind it belong to a turn already running and must not start
    # a second one (in-memory only, like the rest of the session's live state).
    transcript_gen: int = 0
    created_at: str = field(default_factory=_now)
    connected_at: str | None = None
    last_disconnected_at: str | None = None

    def is_current(self, generation_id: int) -> bool:
        """Stage boundaries use this to drop stale work from interrupted turns."""
        return generation_id == self.generation

    def begin_turn(self) -> tuple[str, int]:
        """Start a new assistant turn; returns (turn_id, generation_id)."""
        self.generation += 1
        return f"turn-{uuid.uuid4().hex[:12]}", self.generation

    def invalidate(self) -> int:
        """Barge-in: bump generation so prior turns' text/audio/events are dropped."""
        self.generation += 1
        return self.generation


class SessionManager:
    def __init__(self, db: Database, bus: EventBus):
        self._db = db
        self._bus = bus
        self._sessions: dict[str, Session] = {}
        # ticket -> (session_id, monotonic deadline). In memory, like the sessions
        # themselves: a pass outlives neither the process nor its session.
        self._tickets: dict[str, tuple[str, float]] = {}
        # session_id -> the control socket that currently owns it, so a second
        # connect can close the one it replaces instead of leaving two live.
        self._sockets: dict[str, Any] = {}

    async def create(self, profile_id: str) -> Session:
        row = await self._db.fetchone("SELECT id FROM profiles WHERE id = ?", (profile_id,))
        if not row:
            raise KeyError(f"unknown profile: {profile_id}")
        sid = f"sess-{uuid.uuid4().hex[:12]}"
        await self._db.execute(
            "INSERT INTO sessions (id, profile_id, status, generation, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            (sid, profile_id, "created", 0, _now(), _now()),
        )
        sess = Session(id=sid, profile_id=profile_id)
        self._sessions[sid] = sess
        self._bus.publish(make_event(EventType.SESSION_CREATED, sid))
        return sess

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def check_ws_token(self, session_id: str, token: str) -> bool:
        """The legacy path, kept for LF_WS_ALLOW_SESSION_TOKEN (ADR-071).

        Only consulted when the operator asked for it, because it puts a
        session-lifetime secret in the socket address where logs can see it.
        Compared without short-circuiting, like the admin bearer.
        """
        sess = self._sessions.get(session_id)
        return bool(sess and hmac.compare_digest(sess.ws_token, token or ""))

    def mint_ws_ticket(self, session_id: str) -> tuple[str | None, str]:
        """A single-use pass for one control-socket connect (ADR-071).

        Returns `(ticket, why_not)`: the reason comes back rather than a bare None,
        because "unknown session" and "too many passes outstanding" are different
        answers for whoever asked. Minting it is an authenticated call, which is
        what ties the pass to this session and to nobody else's.
        """
        sess = self._sessions.get(session_id)
        if sess is None:
            return None, "unknown session"
        if sess.status == "closed":
            return None, "session closed"
        self._prune_tickets()
        if len(self._tickets) >= WS_MAX_TICKETS:
            return None, f"{WS_MAX_TICKETS} unused passes are already outstanding"
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = (session_id, time.monotonic() + WS_TICKET_TTL_S)
        return ticket, ""

    def take_ws_ticket(self, ticket: str) -> str | None:
        """Consume a pass and say whose session it opens, or None.

        Popping is the replay protection: the same string never opens a second
        socket, whoever presents it. The pass is 24 random bytes and single-use, so
        a dictionary lookup is not where a timing attack has anything to win.
        """
        if not ticket:
            return None
        got = self._tickets.pop(ticket, None)
        if got is None:
            return None
        session_id, deadline = got
        if deadline < time.monotonic():
            return None
        sess = self._sessions.get(session_id)
        if sess is None or sess.status == "closed":
            return None
        return session_id

    def _prune_tickets(self) -> None:
        now = time.monotonic()
        for key in [k for k, (_, deadline) in self._tickets.items() if deadline < now]:
            self._tickets.pop(key, None)

    async def hand_over_socket(self, session_id: str, sock: Any) -> int:
        """One control socket per session: the newest connect wins (ADR-071).

        Returns the epoch the new socket carries from here on, so it can tell later
        whether it still owns the session. The socket being replaced is closed by
        the server (4409) rather than left half-alive, and that socket's own
        teardown then sees the epoch moved and keeps its hands off a call the new
        socket is still carrying.
        """
        old = self._sockets.get(session_id)
        if old is not None and old is not sock:
            try:
                await old.close(code=4409)
            except Exception:
                # Already gone (the browser navigated away, a proxy dropped it):
                # the normal case, not a fault to raise over.
                pass
        self._sockets[session_id] = sock
        sess = self._sessions.get(session_id)
        if sess is None:
            return 0
        sess.ws_epoch += 1
        return sess.ws_epoch

    def release_socket(self, session_id: str, sock: Any) -> bool:
        """Stop tracking this socket for the session, and say whether it was the
        current one. The identity check matters: a replaced socket must never
        evict the socket that replaced it.
        """
        if self._sockets.get(session_id) is sock:
            self._sockets.pop(session_id, None)
            return True
        return False

    async def mark_connected(self, session_id: str) -> None:
        sess = self._sessions.get(session_id)
        if not sess or sess.status == "closed":
            return
        sess.status = "connected"
        sess.connected_at = _now()
        sess.last_disconnected_at = None
        await self._db.execute(
            "UPDATE sessions SET status=?, updated_at=? WHERE id=?",
            (sess.status, _now(), session_id),
        )
        self._bus.publish(make_event(EventType.SESSION_CONNECTED, session_id))

    async def mark_disconnected(self, session_id: str) -> None:
        sess = self._sessions.get(session_id)
        if not sess or sess.status == "closed":
            return
        sess.status = "disconnected"
        sess.last_disconnected_at = _now()
        await self._db.execute(
            "UPDATE sessions SET status=?, updated_at=? WHERE id=?",
            (sess.status, _now(), session_id),
        )

    async def close(self, session_id: str) -> None:
        sess = self._sessions.get(session_id)
        if not sess:
            return
        sess.status = "closed"
        await self._db.execute(
            "UPDATE sessions SET status=?, updated_at=? WHERE id=?",
            ("closed", _now(), session_id),
        )
        self._bus.publish(make_event(EventType.SESSION_CLOSED, session_id, generation_id=sess.generation))
        self._sessions.pop(session_id, None)
        # A pass for a session that no longer exists is dropped rather than left to
        # expire on its own (ADR-071), and the socket record goes with it.
        for key in [k for k, (sid, _) in self._tickets.items() if sid == session_id]:
            self._tickets.pop(key, None)
        self._sockets.pop(session_id, None)

    def live_ids(self) -> list[str]:
        """Open sessions (close() pops them, so everything here is still live).

        The provider-config manager asks this before it shuts an engine down: a
        session captured its providers at start, so an engine a live session may
        still be using is never yanked away mid-conversation.
        """
        return list(self._sessions)

    def stale_ids(self, ttl_s: int) -> list[str]:
        """Sessions abandoned longer than ttl_s (ADR-023, read by the reaper).

        Two shapes count as abandoned: connected-then-disconnected (the control
        socket went away — the browser tab closed or crashed) and created-but-
        never-connected (the client died between creating the session and
        opening the control socket). A session that is merely idle while still
        connected is never collected, so a silent live call is safe.
        ttl_s <= 0 disables the sweep entirely.
        """
        if ttl_s <= 0:
            return []
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=ttl_s)
        out = []
        for sid, sess in self._sessions.items():
            if sess.status == "disconnected":
                stamp = sess.last_disconnected_at
            elif sess.status == "created":
                stamp = sess.created_at
            else:
                continue
            ts = _ts(stamp)
            if ts is not None and ts <= cutoff:
                out.append(sid)
        return out
