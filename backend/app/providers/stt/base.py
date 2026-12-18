"""Segment-mode STT (Phase 3 pipeline).

Honest scope: this phase transcribes VAD-delimited segments *after* speech
ends. It is NOT streaming STT and we never present it as such. A native
streaming adapter (partials while you speak) is a separate provider type
(STTProvider/STTStream in providers/base.py) that may be added later.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..base import HealthReport, ProviderBase


class SegmentSTT(ProviderBase, ABC):
    """Transcribes a complete audio segment (s16le PCM, 16 kHz mono) to text."""

    model_id: str = ""

    @abstractmethod
    async def transcribe(self, pcm16_mono_16k: bytes) -> str:
        """Return transcript text ('' if nothing recognized). Must be safe to
        await from the event loop; heavy engines must off-load to a thread."""
        ...

    async def warmup(self) -> bool:
        """Bring the engine to its ready state *before* the first segment arrives.

        Engines that load a model lazily override this so the cost lands while
        the browser is still setting up the call instead of inside the first
        sentence the person said. Return True when ready, False when not: a
        False here is never fatal, because the first transcribe() will surface
        the real error through the provider-failure path where a person can see
        it. A no-op engine is ready by definition, hence True here.
        """
        return True
