"""Provider instances available to the running app (built once at startup)."""
from __future__ import annotations

from .base import LLMProvider, ProviderBase


class ProviderRegistry:
    def __init__(self) -> None:
        self._llm: dict[str, LLMProvider] = {}

    def register_llm(self, provider: LLMProvider, key: str | None = None) -> None:
        """Key defaults to the provider's own name; a saved in-app configuration
        registers under its configuration id so the UI can address several of the
        same provider type separately (two Ollama endpoints, for instance).
        """
        self._llm[key or provider.name] = provider

    def unregister_llm(self, key: str) -> None:
        self._llm.pop(key, None)

    def get_llm(self, name: str) -> LLMProvider | None:
        return self._llm.get(name)

    def llm_ids(self) -> list[str]:
        return sorted(self._llm)

    def llm_items(self) -> list[tuple[str, LLMProvider]]:
        """(id, provider) for every registered instance, sorted by id — for the
        surfaces that have to address each saved configuration separately."""
        return [(pid, self._llm[pid]) for pid in self.llm_ids()]

    def describe(self) -> dict:
        return {
            "llm": [
                {"id": pid, "capabilities": sorted(str(c) for c in self._llm[pid].capabilities)}
                for pid in self.llm_ids()
            ]
        }

    async def shutdown(self) -> None:
        for p in self._llm.values():
            await p.shutdown()
