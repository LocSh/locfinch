"""Application configuration. Env prefix LF_ (e.g. LF_ADMIN_TOKEN)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LF_", env_file=".env", extra="ignore")

    app_name: str = "LocFinch"  # shown as the OpenAPI/docs title (LF_APP_NAME)
    data_dir: Path = Field(default=Path("./data"))
    db_path: Path | None = None  # defaults to data_dir/locfinch.db
    admin_token: str | None = None  # bearer token for every admin route; unset = one is generated into data_dir/admin_token (ADR-070)
    allow_unauthenticated: bool = False  # LF_ALLOW_UNAUTHENTICATED=true: no admin token at all (dev box on a trusted network; see app/admin_token.py)
    secret_key: str | None = None  # Fernet key; if unset, one is generated in data_dir
    log_level: str = "INFO"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    ollama_base_url: str = "http://localhost:11434"
    llm_model: str = ""  # default LLM model when a profile names none; "" = first model Ollama lists
    static_dir: Path | None = None  # if set (e.g. built frontend/dist), served at /
    session_disconnected_ttl_s: int = 60  # abandoned-session teardown (ADR-023); 0 = disabled
    ws_allow_session_token: bool = False  # LF_WS_ALLOW_SESSION_TOKEN=true: the control socket accepts the session's long-lived token in its address instead of a single-use pass (ADR-071)
    recording_max_sessions: int = 20  # recording retention (ADR-059, the maintainer's pick 2026-12-13): how many sessions keep their WAVs; 0 = keep every session's audio
    ice_turn_url: str | None = None  # optional TURN server (vf-turn compose profile)
    ice_turn_user: str | None = None
    ice_turn_pass: str | None = None
    stt_engine: str = "faster_whisper"  # SHIPPED DEFAULT (ADR-058, the maintainer's pick 2026-12-13, measured in docs/STT_EVALUATION.md): "" = STT off; mock = deterministic test engine; built-ins: mock, faster_whisper
    stt_model: str = ""  # engine model id; faster_whisper default: base.en
    tts_engine: str = "goldfinch"  # SHIPPED DEFAULT (ADR-058, ADR-037's measured recommendation): flockspeech Goldfinch — expressive, CPU-only, no weight download. piper = the neutral fallback; mock = 220 Hz tones (plumbing, NOT speech); "" = text only. Built-ins: mock, piper, kokoro, goldfinch
    tts_voice: str = ""  # "" = the engine's own default (goldfinch: flockspeech's "goldfinch"; piper: en_US-lessac-medium; kokoro: the server's default_voice)
    tts_voice_dir: str = ""  # "" = <data_dir>/tts-voices (piper weights only)
    tts_base_url: str = ""  # Kokoro-FastAPI server URL, required for LF_TTS_ENGINE=kokoro
    tts_model: str = ""  # engine model id; "" = kokoro (the server's other ids come from GET /v1/models)
    speech_style: str = "natural"  # speech-direction preset (ADR-036): natural, expressive, professional, custom
    speech_custom: str = ""  # JSON flags when speech_style=custom (see docs/EXPRESSIVE_SPEECH.md)
    speech_chunk_max_chars: int = 240  # coalesced-synthesis budget per speak call (ADR-039); 0 disables merging
    speech_chunk_min_chars: int = 60  # short-clause fold threshold (ADR-039); see docs/CONFIG.md
    ha_url: str = ""  # Home Assistant base URL (Phase 7); "" = integration disabled
    ha_token: str = ""  # HA long-lived access token; never leaves the backend, never logged
    ha_allowed_domains: list[str] = Field(
        default_factory=lambda: ["light", "switch", "climate", "media_player", "scene", "script"]
    )  # service-call allowlist for POST /ha/call (safety rail, not a sandbox)


def get_settings() -> Settings:
    return _settings()


@lru_cache
def _settings() -> Settings:
    return Settings()
