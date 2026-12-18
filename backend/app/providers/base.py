"""Provider interfaces and capability advertisement (spec §7). Filled by adapters in later phases."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import AsyncIterator


class STTCap(StrEnum):
    STREAMING_INPUT = "streaming_input"
    PARTIALS = "partials"
    FINALS = "finals"
    LANGUAGE = "language"
    ENDPOINTING = "endpointing"


class LLMCap(StrEnum):
    STREAMING = "streaming"
    TOOLS = "tools"
    CANCELLATION = "cancellation"
    MODEL_DISCOVERY = "model_discovery"
    SETTINGS = "settings"
    # the provider can say which of its models it is holding resident, and can be
    # asked to let one go (Ollama: /api/ps and keep_alive=0). A hosted API
    # provider keeps nothing on this machine and does not claim this.
    MODEL_MEMORY = "model_memory"


class TTSCap(StrEnum):
    STREAMING_AUDIO = "streaming_audio"
    VOICE_DISCOVERY = "voice_discovery"
    VOICE_SELECT = "voice_select"
    FORMAT = "format"
    CANCELLATION = "cancellation"
    CONTROLS = "controls"
    EXPRESSIVE = "expressive"  # accepts the engine's inline markup (see core.expressive)


class DirectiveMap(dict):
    """Engine-standard vocalization key -> provider-native inline markup.
    Keys missing from the map have no native form (the engine approximates)."""


@dataclass
class HealthReport:
    ok: bool
    detail: str = ""
    latency_ms: float | None = None


@dataclass
class TranscriptEvent:
    text: str
    is_final: bool
    stable_prefix: str = ""  # committed portion of partial text, when provider supports it


@dataclass
class AudioChunk:
    pcm16: bytes
    sample_rate: int
    channels: int = 1


@dataclass
class ModelInfo:
    id: str
    size_bytes: int | None = None
    supports_tools: bool | None = None  # None = unknown/unverified


@dataclass
class VoiceInfo:
    id: str
    language: str | None = None


class STTStream(ABC):
    @abstractmethod
    async def feed(self, pcm16_mono_16k: bytes) -> None: ...
    @abstractmethod
    def drain(self) -> AsyncIterator[TranscriptEvent]: ...
    @abstractmethod
    async def close(self) -> None: ...


class ProviderBase(ABC):
    name: str = ""
    capabilities: frozenset = frozenset()

    @abstractmethod
    async def test(self) -> HealthReport: ...
    @abstractmethod
    async def shutdown(self) -> None: ...


class STTProvider(ProviderBase, ABC):
    capabilities: frozenset[STTCap]

    @abstractmethod
    async def open_stream(self, *, language: str | None = None) -> STTStream: ...


class LLMProvider(ProviderBase, ABC):
    capabilities: frozenset[LLMCap]

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]: ...

    @abstractmethod
    def generate(self, messages: list[dict], *, model: str | None = None,
                 settings: dict | None = None,
                 tools: list[dict] | None = None) -> AsyncIterator[dict]:
        """Yield {'text': str} deltas and/or {'tool_call': {...}} then a final
        {'done': True, 'finish_reason': str}. Cancellation: aclose() the iterator."""
        ...


class TTSProvider(ProviderBase, ABC):
    capabilities: frozenset[TTSCap]

    @abstractmethod
    async def list_voices(self) -> list[VoiceInfo]: ...

    @abstractmethod
    def synthesize(self, text: str, *, voice: str | None = None,
                   settings: dict | None = None) -> AsyncIterator[AudioChunk]:
        """Cancellation: aclose() the iterator. text may contain the engine's
        expressive markup ONLY if TTSCap.EXPRESSIVE is advertised (the engine
        sanitizes text for providers that do not)."""
        ...

    def expressive_tags(self) -> dict:
        """Engine-standard vocalization keys -> provider-native markup (see
        core.expressive.VOCALIZATIONS). {} when no native expressive form."""
        return {}

    async def warmup(self) -> bool:
        """Bring a *local* engine to its ready state before the first reply of a
        call has to wait for it (ADR-091, the TTS twin of the speech-engine
        warm-up in ADR-090). An engine that binds weights on first use pays that
        load inside the first synthesis; measured in the serving container, two
        runs each: Piper reached the first audio chunk in 334-378 ms cold against
        72-89 ms warm, Goldfinch in 492-535 ms against 137-142 ms.

        Return True when ready, False when not. False is never fatal: the first
        synthesize() raises the real error through the provider-failure path,
        where a person can see it, which is the reason the warm-up does not get
        to be the thing that fails a call. An engine with nothing local to load
        (a Kokoro or OpenAI-compatible server, the mock tone engine) is ready by
        definition, hence True here.
        """
        return True
