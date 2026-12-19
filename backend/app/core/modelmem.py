"""What the language-model provider is holding in memory, and letting go of it (ADR-067).

Why this exists: a 12B model stays resident in GPU memory after the last reply,
which is what makes the next reply fast — but on a box that also runs the rest of
the desktop, that memory is worth being able to hand back on purpose.

Honesty rules this module lives by:

* Only a provider that declares MODEL_MEMORY is asked. A hosted API provider
  (OpenAI-style, Anthropic) keeps its weights on someone else's hardware, so it
  gets a sentence saying so — never an empty list that looks like a measurement.
* Every byte figure is the provider's own number (Ollama's /api/ps "size_vram").
  Nothing here estimates VRAM from a model name or a parameter count.
* Unloading is verified by re-reading the provider's list. If the model is
  *still* resident, the result says so, with its memory still counted.
* Freeing is temporary by design: the next reply loads the model again, which
  costs a pause on that reply. The UI says that, rather than implying the model
  is gone for good.
"""
from __future__ import annotations

import asyncio
from typing import Any

from ..providers.base import LLMCap, LLMProvider
from ..providers.failures import scrub_secrets
from ..providers.registry import ProviderRegistry

# Ollama releases the runner as the keep_alive=0 request lands, so a re-read a
# moment later is the measurement. Patched down in tests; not a claim of timing.
SETTLE_S = 0.8

_NO_MEASUREMENT = ("does not report what it keeps in memory, so there is nothing "
                   "measured here to free")


class UnknownProvider(KeyError):
    """A saved provider configuration id the registry does not have."""


def _reports_memory(p: LLMProvider) -> bool:
    """True only for a provider that both says it can and shows the means: the
    capability alone would be a promise we cannot keep."""
    return (str(LLMCap.MODEL_MEMORY) in {str(c) for c in p.capabilities}
            and hasattr(p, "loaded_models") and hasattr(p, "unload_model"))


def _rows(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Provider dicts -> the small shape the UI draws. Numbers are the provider's."""
    return [{
        "name": str(m.get("name") or "?"),
        "vram_bytes": int(m.get("size_vram") or 0),
        "size_bytes": int(m.get("size") or 0),
        "expires_at": m.get("expires_at"),
    } for m in models]


def _vram_total(rows: list[dict[str, Any]]) -> int:
    return sum(int(r["vram_bytes"]) for r in rows)


async def loaded_by_provider(registry: ProviderRegistry) -> list[dict[str, Any]]:
    """Per provider: what it says is resident, or why that cannot be known."""
    out: list[dict[str, Any]] = []
    for pid, provider in registry.llm_items():
        entry: dict[str, Any] = {"config_id": pid, "provider": provider.name,
                                 "can_unload": _reports_memory(provider)}
        if not entry["can_unload"]:
            entry["models"] = []
            entry["vram_bytes"] = 0
            entry["note"] = f"{provider.name} {_NO_MEASUREMENT}"
            out.append(entry)
            continue
        try:
            rows = _rows(await provider.loaded_models())
            entry["models"] = rows
            entry["vram_bytes"] = _vram_total(rows)
        except Exception as exc:  # noqa: BLE001 - report the failure, never hide the row
            entry["models"] = []
            entry["vram_bytes"] = 0
            entry["error"] = f"{exc.__class__.__name__}: {scrub_secrets(str(exc))}"
        out.append(entry)
    return out


async def unload_models(registry: ProviderRegistry, *, model: str | None = None,
                        config_id: str | None = None) -> dict[str, Any]:
    """Ask providers to let go of `model` (or every model they report loaded).

    Returns what was attempted, what the provider then says is still resident,
    and the memory before/after from the provider's own numbers.
    """
    if config_id is not None and registry.get_llm(config_id) is None:
        raise UnknownProvider(f"no provider configuration {config_id!r}")

    results: list[dict[str, Any]] = []
    for pid, provider in registry.llm_items():
        if config_id is not None and pid != config_id:
            continue
        if not _reports_memory(provider):
            results.append({"config_id": pid, "provider": provider.name,
                            "attempted": [], "freed": [],
                            "note": f"{provider.name} {_NO_MEASUREMENT}"})
            continue
        entry: dict[str, Any] = {"config_id": pid, "provider": provider.name,
                                 "attempted": [], "freed": []}
        try:
            before = _rows(await provider.loaded_models())
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"could not read what is loaded: {scrub_secrets(str(exc))}"
            results.append(entry)
            continue
        entry["before"] = before
        entry["vram_before_bytes"] = _vram_total(before)
        names = [r["name"] for r in before]
        if model is None:
            want = names
        elif model in names:
            want = [model]
        else:
            # naming a model that is not resident is an observation, not a failure
            entry["note"] = (f"{model} is not loaded on this provider right now, "
                             f"so there was nothing to free ({', '.join(names) or 'nothing loaded'})")
            entry["after"] = before
            entry["vram_after_bytes"] = entry["vram_before_bytes"]
            results.append(entry)
            continue
        for name in want:
            try:
                await provider.unload_model(name)
                entry["attempted"].append(name)
            except Exception as exc:  # noqa: BLE001 - one model failing must not stop the rest
                entry.setdefault("errors", []).append(f"{name}: {scrub_secrets(str(exc))}")
        if entry["attempted"]:
            await asyncio.sleep(SETTLE_S)
        try:
            after = _rows(await provider.loaded_models())
        except Exception as exc:  # noqa: BLE001 - the ask went out; say we cannot confirm
            entry["error"] = f"unload sent for {', '.join(entry['attempted'])}, " \
                             f"but the provider would not confirm: {scrub_secrets(str(exc))}"
            results.append(entry)
            continue
        entry["after"] = after
        entry["vram_after_bytes"] = _vram_total(after)
        gone = {r["name"] for r in before} - {r["name"] for r in after}
        entry["freed"] = [n for n in entry["attempted"] if n in gone]
        entry["still_loaded"] = [r["name"] for r in after]
        entry["freed_bytes"] = entry["vram_before_bytes"] - entry["vram_after_bytes"]
        results.append(entry)

    return {
        "providers": results,
        "vram_before_bytes": sum(int(r.get("vram_before_bytes") or 0) for r in results),
        "vram_after_bytes": sum(int(r.get("vram_after_bytes") or 0) for r in results),
        # the reload cost of a free, stated here so the UI never has to invent it
        "note": ("A freed model loads again by itself on the next reply to that "
                 "provider, which pays the load time once."),
    }
