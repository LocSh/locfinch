"""Deterministic mock segment STT for tests and pipeline wiring (no audio model)."""
from __future__ import annotations

from .base import SegmentSTT
from ..base import HealthReport


class MockSegmentSTT(SegmentSTT):
    name = "mock"
    capabilities = frozenset()
    model_id = "mock-deterministic"

    def __init__(self, fixed_text: str | None = None) -> None:
        self._fixed = fixed_text
        self.calls = 0

    async def transcribe(self, pcm16_mono_16k: bytes) -> str:
        self.calls += 1
        if self._fixed is not None:
            return self._fixed
        ms = round(len(pcm16_mono_16k) / 2 / 16000 * 1000)
        return f"[mock speech {ms} ms]"

    async def test(self) -> HealthReport:
        return HealthReport(ok=True, detail="mock stt")

    async def shutdown(self) -> None:
        return None
