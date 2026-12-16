"""Versioned event protocol (v1). See docs/EVENT_PROTOCOL.md.

Envelope fields: v, type, session_id, turn_id, generation_id, request_id, ts, payload.
Consumers MUST validate generation_id against the session's current generation and
drop stale events (ADR-004).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

EVENT_PROTOCOL_VERSION = 1


class EventType(StrEnum):
    SESSION_CREATED = "session.created"
    SESSION_CONNECTED = "session.connected"
    SESSION_CLOSED = "session.closed"
    USER_SPEECH_STARTED = "user.speech_started"
    USER_SPEECH_STOPPED = "user.speech_stopped"
    USER_TRANSCRIPT_PARTIAL = "user.transcript.partial"
    USER_TRANSCRIPT_FINAL = "user.transcript.final"
    ASSISTANT_THINKING = "assistant.thinking"
    ASSISTANT_RESPONSE_STARTED = "assistant.response.started"
    ASSISTANT_TEXT_DELTA = "assistant.text.delta"
    ASSISTANT_SPEECH_STARTED = "assistant.speech.started"
    ASSISTANT_AUDIO_CHUNK = "assistant.audio.chunk"  # avatar/diagnostics only, not browser audio
    ASSISTANT_INTERRUPTED = "assistant.interrupted"
    ASSISTANT_RESPONSE_COMPLETED = "assistant.response.completed"
    ASSISTANT_ERROR = "assistant.error"
    TOOL_CALL_STARTED = "tool.call.started"
    TOOL_CALL_COMPLETED = "tool.call.completed"
    TOOL_CONFIRM_REQUIRED = "tool.confirm.required"    # v1-additive: action held for user approval
    TOOL_CONFIRM_RESOLVED = "tool.confirm.resolved"    # approved/denied/expired + result if executed
    PROVIDER_ERROR = "provider.error"
    METRICS_LATENCY = "metrics.latency"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Event(BaseModel):
    v: int = EVENT_PROTOCOL_VERSION
    type: EventType
    session_id: str
    turn_id: str = ""
    generation_id: int = 0
    request_id: str | None = None
    ts: datetime = Field(default_factory=utcnow)
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_json(self) -> str:
        return self.model_dump_json()


def make_event(
    type_: EventType,
    session_id: str,
    *,
    turn_id: str = "",
    generation_id: int = 0,
    request_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> Event:
    return Event(
        type=type_,
        session_id=session_id,
        turn_id=turn_id,
        generation_id=generation_id,
        request_id=request_id,
        payload=payload or {},
    )


def parse_event(raw: str | bytes | dict) -> Event:
    """Parse an event from JSON text/dict; raises pydantic.ValidationError if invalid."""
    if isinstance(raw, dict):
        return Event.model_validate(raw)
    return Event.model_validate_json(raw)
