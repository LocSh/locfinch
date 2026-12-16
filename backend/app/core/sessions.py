"""Session lifecycle + generation-ID model (ADR-004)."""
from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..events.bus import EventBus
from ..events.schemas import EventType, make_event
from ..db.database import Database

VALID_STATUSES = ("created", "connected", "disconnected", "closed")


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
        sess = self._sessions.get(session_id)
        return bool(sess and sess.ws_token == token)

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
