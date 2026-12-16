"""Recording retention: the newest N sessions keep their audio (ADR-059).

Shipped decision 2026-12-13 (ADR-059): retention is bounded by a COUNT OF SESSIONS,
not a byte quota and not a wall-clock age. Bytes are what a session costs, not what
it means — "keep 50 MB" silently splits a long call in half, and an age limit keeps
one afternoon of calls while dropping a month-old call the maintainer still wants. A
session count is the thing the Conversations page already counts. LF_RECORDING_MAX_SESSIONS
sets the cap; 0 keeps every session's audio (the manual surface in the UI stays the only
way to remove files, and the disk audit says so).

What is swept, and what is not:
- Only the two WAVs under recordings/<session_id>/ are swept. The session row in the
  history list survives: this product never stored the spoken words (ADR-018's two-track
  recording, ADR-023's teardown), so a swept session still appears on the Conversations
  page — with no recordings attached, and that is what it shows.
- A session whose recorder is still running is never swept. That is the same rail
  DELETE /recordings/{session_id} answers 409 on (ADR-020): deleting a live recording
  is not a policy decision, it is a mistake.
- The sweep runs at start-up and every time a recorder stops (session close, the
  reaper's teardown, and POST /recording {on:false}), so the cap is real the moment a
  call ends rather than only after the next restart.
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger("locfinch.retention")

_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_WAV_RE = re.compile(r"^(mic|assistant)\.wav$")


def _dir_bytes(d: Path) -> int:
    """Bytes this session's recording actually costs: the two WAVs only.

    Anything else that happens to sit in the folder is left alone, so the number
    reported is the number the sweep is accountable for.
    """
    return sum(p.stat().st_size for p in d.glob("*.wav") if _WAV_RE.fullmatch(p.name))


def _sweepable(d: Path, live: set[str]) -> bool:
    """A folder the policy may remove: named like a session, and not recording now."""
    return d.is_dir() and bool(_SID_RE.fullmatch(d.name)) and d.name not in live


def _plan(base: Path, keep: int, live: set[str]) -> list[Path]:
    """The session folders over the cap, oldest first (pure — no filesystem writes).

    Newest is decided by the folder's own mtime, the same number the disk audit in
    GET /recordings sorts by and the Audio page prints, so the list a visitor sees
    and the list the policy acts on cannot disagree.
    """
    if not base.is_dir():
        return []
    found = [d for d in base.iterdir() if _sweepable(d, live)]
    if keep <= 0 or len(found) <= keep:
        return []
    newest_first = sorted(found, key=lambda d: d.stat().st_mtime, reverse=True)
    return list(reversed(newest_first[keep:]))


def sweep_once(state) -> dict:
    """Enforce the cap now. Returns what it did, so the caller can report it honestly."""
    settings = state.settings
    keep = settings.recording_max_sessions
    base = Path(settings.data_dir) / "recordings"
    live = {
        sid
        for sid, entry in getattr(state, "webrtc", {}).items()
        if entry.get("recorder") is not None and not entry["recorder"].closed
    }
    doomed = _plan(base, keep, live)
    removed = []
    freed = 0
    for d in doomed:
        freed += _dir_bytes(d)
        try:
            shutil.rmtree(d)
            removed.append(d.name)
        except OSError:
            log.warning("retention: could not remove %s", d, exc_info=True)
    if removed:
        log.info(
            "retention swept %d session recording(s) (%d bytes freed) under %s; "
            "keeping the newest %d (live recordings never swept)",
            len(removed),
            freed,
            base,
            keep,
        )
    return {
        "max_sessions": keep,
        "kept": len([d for d in base.iterdir() if _sweepable(d, live)]) if base.is_dir() else 0,
        "removed": removed,
        "freed_bytes": freed,
        "live_skipped": sorted(live),
    }
