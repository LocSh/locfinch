"""Pending Home Assistant actions awaiting explicit user approval (ADR-022).

When a profile's confirm_entities match a ha_call_service target, the orchestrator
does NOT execute it: it parks the call here as a pending confirmation, tells the
model plainly that nothing happened, and the user approves/denies via REST (Voice
page card). Approval re-runs the call through the full allowlist enforcement.
Expiry is lazy (checked on read/act) — no background timers.
"""
from __future__ import annotations

import time

from .ha_tools import Action

CONFIRM_TTL_S = 120
MAX_PENDING = 3


def prune(session) -> None:
    now = time.time()
    for cid in [cid for cid, p in session.pending_confirms.items()
                if now - p["created_at"] > CONFIRM_TTL_S]:
        session.pending_confirms.pop(cid, None)


def pending_list(session) -> list[dict]:
    """Public view of live pendings (used by GET /sessions/{id}).

    The card shows the *normalized* action and its fingerprint, not the raw model
    arguments, because the normalized action is exactly what approving will execute.
    """
    prune(session)
    out = []
    for p in session.pending_confirms.values():
        stored = p.get("action") or {}
        action = Action.from_dict(stored) if stored else None
        out.append({"confirm_id": p["id"], "name": p["name"], "args": p["args"],
                    "action": (action.describe() if action else ""),
                    "fingerprint": p.get("fingerprint", ""),
                    "turn_id": p["turn_id"],
                    "expires_in_s": max(0, round(CONFIRM_TTL_S - (time.time() - p["created_at"])))})
    return out
