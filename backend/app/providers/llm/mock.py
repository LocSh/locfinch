"""Deterministic mock LLM for tests and offline UI development."""
from __future__ import annotations

import asyncio

from ..base import HealthReport, LLMCap, LLMProvider, ModelInfo


class MockLLM(LLMProvider):
    name = "mock_llm"
    capabilities = frozenset({LLMCap.STREAMING, LLMCap.CANCELLATION, LLMCap.MODEL_DISCOVERY})

    def __init__(self) -> None:
        self.cancel_observed = False  # set True if a stream was closed before done

    async def test(self) -> HealthReport:
        return HealthReport(ok=True, detail="mock provider (deterministic)", latency_ms=0.0)

    async def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id="mock-echo", size_bytes=None, supports_tools=False)]

    def generate(self, messages: list[dict], *, model: str | None = None,
                 settings: dict | None = None, tools: list[dict] | None = None):
        settings = settings or {}
        delay = float(settings.get("delay_s", 0.0))
        chunks = settings.get("chunks") or ["This ", "is ", "a ", "mock ", "reply."]
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        if settings.get("echo"):
            chunks = [f'You said: "{last_user}"']

        async def _gen():
            finished = False
            try:
                for c in chunks:
                    if delay:
                        await asyncio.sleep(delay)
                    yield {"text": c}
                finished = True
                yield {"done": True, "finish_reason": "stop"}
            finally:
                if not finished:
                    self.cancel_observed = True
        return _gen()

    async def shutdown(self) -> None:
        return None
