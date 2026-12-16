"""Profile model (spec §17) and CRUD manager with versioning."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator, model_validator

from ..db.database import Database


class ProviderSelection(BaseModel):
    provider: str
    model: str | None = None          # LLM model tag / STT model id
    voice: str | None = None          # TTS voice
    settings: dict = Field(default_factory=dict)  # non-secret provider settings

class VadConfig(BaseModel):
    """Per-profile VAD overrides. Every knob is optional: None means 'use the
    global runtime VAD setting' (editable on the Diagnostics page / PUT
    /system/vad). Ranges mirror core.vad.VAD_LIMITS; the effective config is
    global merged with these overrides, snapshotted onto each session at
    creation and applied when its WebRTC offer arrives (never to running
    VAD tasks)."""
    start_threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    end_threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    min_silence_ms: int | None = Field(default=None, ge=100, le=3000)
    max_speech_s: float | None = Field(default=None, ge=5.0, le=120.0)
    pad_ms: int | None = Field(default=None, ge=0, le=500)

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_block(cls, data):
        # Pre-Phase-6 profiles stored an unused vad block (model/threshold/
        # min_speech_ms...). One field name collided with the new knobs, which
        # would silently pin e.g. min_silence_ms to the old 500 default. The
        # legacy shape carried no real VAD settings, so drop it -> all global.
        if isinstance(data, dict) and ({"model", "threshold", "min_speech_ms"} & data.keys()):
            return {}
        return data

    @model_validator(mode="after")
    def _hysteresis(self) -> "VadConfig":
        # Only provable at profile level when BOTH ends are overridden; a mixed
        # invalid pair (override vs global) is clamped at session start with a
        # warning in core.vad.resolve_vad_cfg.
        if (self.start_threshold is not None and self.end_threshold is not None
                and self.end_threshold >= self.start_threshold):
            raise ValueError("vad.end_threshold must be strictly below vad.start_threshold")
        return self

INTERRUPTION_MODES = ("disabled", "smart", "aggressive")


class InterruptionConfig(BaseModel):
    """Barge-in policy, applied per session at creation (snapshot) and enforced
    in routes_webrtc.on_vad:
      disabled   — user speech never interrupts a live assistant turn
      smart      — interrupt only once VAD speech is sustained smart_speech_ms
                   AND still in the same segment when the timer fires
      aggressive — interrupt immediately at speech_start
    """
    mode: str = "smart"  # disabled|smart|aggressive
    smart_speech_ms: int = Field(default=400, ge=0, le=3000)

    @field_validator("mode")
    @classmethod
    def _known_mode(cls, v: str) -> str:
        if v not in INTERRUPTION_MODES:
            raise ValueError(f"interruption.mode must be one of {INTERRUPTION_MODES}")
        return v

class AudioConfig(BaseModel):
    echo_cancellation: bool = True
    noise_suppression: bool = True
    auto_gain_control: bool = True

class HistoryConfig(BaseModel):
    max_turns: int = 20

class HomeAssistantConfig(BaseModel):
    enabled: bool = False
    url: str | None = None
    allowed_entities: list[str] = Field(default_factory=list)
    confirm_entities: list[str] = Field(default_factory=list)

    @field_validator("allowed_entities", "confirm_entities")
    @classmethod
    def _valid_entities(cls, v: list[str], info) -> list[str]:
        if len(v) > 25:
            raise ValueError(f"home_assistant.{info.field_name}: at most 25 entries")
        for e in v:
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}(\.[a-zA-Z0-9_-]{1,100}|\.\*)?", e):
                raise ValueError(
                    f"home_assistant.{info.field_name} entry {e!r} must be an entity_id "
                    "(e.g. light.desk), a domain (e.g. light) or a domain.* glob")
        return v

class AvatarConfig(BaseModel):
    enabled: bool = False
    pixel_streaming_url: str | None = None

class ProfileDoc(BaseModel):
    name: str
    description: str = ""
    quick_start: bool = True
    system_prompt: str = (
        "You are LocFinch, a helpful voice assistant. "
        "Answer briefly and conversationally; your output is spoken aloud."
    )
    stt: ProviderSelection = ProviderSelection(provider="mock_stt")
    llm: ProviderSelection = ProviderSelection(provider="ollama", settings={
        "temperature": 0.7, "top_p": 0.9, "top_k": 40,
        "repeat_penalty": 1.1, "seed": -1,
    })
    tts: ProviderSelection = ProviderSelection(provider="mock_tts")
    vad: VadConfig = VadConfig()
    interruption: InterruptionConfig = InterruptionConfig()
    audio: AudioConfig = AudioConfig()
    history: HistoryConfig = HistoryConfig()
    home_assistant: HomeAssistantConfig = HomeAssistantConfig()
    avatar: AvatarConfig = AvatarConfig()


class Profile(BaseModel):
    id: str
    name: str
    version: int
    is_active: bool
    doc: ProfileDoc
    created_at: str
    updated_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProfileManager:
    DEFAULT_PROFILE_ID = "profile-quickstart"

    def __init__(self, db: Database):
        self._db = db

    async def ensure_defaults(self) -> None:
        if await self._db.fetchone("SELECT id FROM profiles WHERE id = ?", (self.DEFAULT_PROFILE_ID,)):
            return
        doc = ProfileDoc(name="Quick Start")
        await self._insert(self.DEFAULT_PROFILE_ID, doc, is_active=True)

    async def list(self) -> list[Profile]:
        rows = await self._db.fetchall("SELECT * FROM profiles ORDER BY created_at")
        return [self._row_to_profile(r) for r in rows]

    async def get(self, profile_id: str) -> Profile | None:
        row = await self._db.fetchone("SELECT * FROM profiles WHERE id = ?", (profile_id,))
        return self._row_to_profile(row) if row else None

    async def get_active(self) -> Profile | None:
        row = await self._db.fetchone("SELECT * FROM profiles WHERE is_active = 1 LIMIT 1")
        return self._row_to_profile(row) if row else None

    async def create(self, doc: ProfileDoc, profile_id: str | None = None) -> Profile:
        pid = profile_id or f"profile-{uuid.uuid4().hex[:12]}"
        await self._insert(pid, doc, is_active=False)
        p = await self.get(pid)
        assert p
        return p

    async def update(self, profile_id: str, doc: ProfileDoc) -> Profile | None:
        existing = await self.get(profile_id)
        if not existing:
            return None
        await self._db.execute(
            "UPDATE profiles SET name=?, version=?, doc=?, updated_at=? WHERE id=?",
            (doc.name, existing.version + 1, doc.model_dump_json(), _now(), profile_id),
        )
        return await self.get(profile_id)

    async def delete(self, profile_id: str) -> bool:
        cur = await self._db.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        return cur.rowcount > 0

    async def session_count(self, profile_id: str) -> int:
        row = await self._db.fetchone(
            "SELECT COUNT(*) AS n FROM sessions WHERE profile_id = ?", (profile_id,))
        return int(row["n"]) if row else 0

    async def delete_sessions(self, profile_id: str) -> int:
        """Session history rows for a profile (only via explicit purge)."""
        cur = await self._db.execute("DELETE FROM sessions WHERE profile_id = ?", (profile_id,))
        return cur.rowcount

    async def duplicate(self, profile_id: str) -> Profile | None:
        existing = await self.get(profile_id)
        if not existing:
            return None
        doc = existing.doc.model_copy()
        doc.name = f"{existing.name} (copy)"
        return await self.create(doc)

    async def activate(self, profile_id: str) -> Profile | None:
        if not await self.get(profile_id):
            return None
        await self._db.execute("UPDATE profiles SET is_active = 0")
        await self._db.execute("UPDATE profiles SET is_active = 1 WHERE id = ?", (profile_id,))
        return await self.get(profile_id)

    async def _insert(self, pid: str, doc: ProfileDoc, is_active: bool) -> None:
        await self._db.execute(
            "INSERT INTO profiles (id, name, version, is_active, doc, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (pid, doc.name, 1, int(is_active), doc.model_dump_json(), _now(), _now()),
        )

    @staticmethod
    def _row_to_profile(row) -> Profile:
        return Profile(
            id=row["id"],
            name=row["name"],
            version=row["version"],
            is_active=bool(row["is_active"]),
            doc=ProfileDoc.model_validate_json(row["doc"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
