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
