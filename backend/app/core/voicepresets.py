"""Curated voice presets for the setup wizard and the Providers page.

Honesty rules (ADR-040): every upstream voice id listed here was verified against
the source project's own docs/model card — nothing is invented. Piper presets are
computed from the weight files actually on disk, so a preset is only offered when
the model really exists. The lists carry plain-language descriptions (what the
voice sounds like, accent + language) and an expressive flag: expressive True
means the model itself can carry non-lexical cues (Goldfinch's laughter tags),
not that some layer faked emotion.

Sources are recorded as DATA (urls the UI can link), never as unverified claims
about versions.
"""
from __future__ import annotations

from pathlib import Path

from ..config import get_settings

# ---------------------------------------------------------------------------
# Kokoro-FastAPI voice ids (official Kokoro-82M set; curated subset)
# ---------------------------------------------------------------------------
KOKORO_SOURCE = {"label": "Kokoro-82M official voices",
                 "url": "https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md"}

KOKORO_VOICES: tuple[dict, ...] = (
    {"id": "af_heart", "speaker": "female", "language": "US English",
     "quality": "A", "expressive": False,
     "desc": "warm, steady narrator — the flagship voice of the set (best upstream quality grade)"},
    {"id": "af_bella", "speaker": "female", "language": "US English",
     "quality": "A-", "expressive": False,
     "desc": "clear, even female reading voice, close to af_heart"},
    {"id": "af_nicole", "speaker": "female", "language": "US English",
     "quality": "B-", "expressive": False,
     "desc": "soft close-mic feel (upstream notes headphones-like intimacy)"},
    {"id": "am_fenrir", "speaker": "male", "language": "US English",
     "quality": "C+", "expressive": False,
     "desc": "distinctive lower male voice, a bit rougher at the edges"},
    {"id": "am_michael", "speaker": "male", "language": "US English",
     "quality": "C+", "expressive": False,
     "desc": "conversational male, relaxed pacing"},
    {"id": "bf_emma", "speaker": "female", "language": "British English",
     "quality": "B-", "expressive": False,
     "desc": "proper British female diction — good for reading prose aloud"},
    {"id": "bm_george", "speaker": "male", "language": "British English",
     "quality": "C", "expressive": False,
     "desc": "male British voice, warmer than clipped"},
    {"id": "jf_alpha", "speaker": "female", "language": "Japanese",
     "quality": "C+", "expressive": False,
     "desc": "Japanese female voice (pair with jm_kumo for a male counterpart)"},
    {"id": "zf_xiaobei", "speaker": "female", "language": "Chinese (Mandarin)",
     "quality": "C+", "expressive": False,
     "desc": "Mandarin female voice; use for Chinese text"},
    {"id": "ff_siwis", "speaker": "female", "language": "French",
     "quality": "B-", "expressive": False,
     "desc": "French female voice, nasal in the way real French is"},
    {"id": "ef_dora", "speaker": "female", "language": "Spanish",
     "quality": "C+", "expressive": False,
     "desc": "Spanish female voice (Latin American diction)"},
    {"id": "if_sara", "speaker": "female", "language": "Italian",
     "quality": "C+", "expressive": False,
     "desc": "Italian female voice, singsong vowels"},
)

# ---------------------------------------------------------------------------
# Piper voices: present = weight files on disk; upstream = common downloads
# ---------------------------------------------------------------------------
PIPER_VOICE_DIR_CANDIDATES: tuple[str, ...] = (
    "backend/models/tts-voices", "models/tts-voices")

PIPER_SOURCE = {"label": "Piper voice collection",
                "url": "https://huggingface.co/rhasspy/piper-voices"}

PIPER_UPSTREAM: tuple[dict, ...] = (
    {"id": "en_US-lessac-medium",
     "speaker": "female", "language": "US English",
     "desc": "the workhorse Piper voice: clear, neutral US English at medium size",
     "download": "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
     "expressive": False},
)


def _piper_voice_dir() -> Path:
    """The one folder Piper reads and writes weights in, for this deployment.

    The same rule the adapter follows (``build_tts("piper")`` with a blank
    voice_dir), stated once so the page can name the folder a person could put a
    ``.onnx`` into instead of leaving them to guess (ADR-065).
    """
    settings = get_settings()
    return (Path(settings.tts_voice_dir) if settings.tts_voice_dir
            else Path(settings.data_dir) / "tts-voices")


def _piper_present() -> list[dict]:
    """Voice weights actually on disk in the configured voice dir (or repo copy).

    Two files per voice (.onnx + .onnx.json) are required before a preset counts
    as present — matching what a Piper runtime would load.
    """
    wanted: list[Path] = [_piper_voice_dir()]
    wanted.extend(Path(c) for c in PIPER_VOICE_DIR_CANDIDATES)

    found: list[dict] = []
    seen: set[str] = set()
    for d in wanted:
        if not d.is_dir():
            continue
        for onnx in sorted(d.glob("*.onnx")):
            stem = onnx.name[:-5]
            if stem in seen or not (onnx.with_suffix(".onnx.json")).is_file():
                continue
            seen.add(stem)
            found.append({"id": stem, "path": str(onnx), "present": True})
    return found


# ---------------------------------------------------------------------------
# Goldfinch / Junco (the flockspeech wheel — runs inside this box)
# ---------------------------------------------------------------------------
GOLDFINCH_SOURCE = {"label": "flockspeech (Goldfinch / Junco)",
                    "url": "https://github.com/flockspeech/flockspeech"}

GOLDFINCH_VOICES: tuple[dict, ...] = (
    {"id": "goldfinch", "speaker": "female", "language": "US English",
     "expressive": True,
     "desc": "relaxed conversational US English — the model talks like it is "
             "chatting, and laughs on cue with its own sound tags (no prompting trick)"},
    {"id": "junco", "speaker": "male", "language": "US English",
     "expressive": False,
     "desc": "neutral reading voice — reads text plainly, good for narration"},
)


def presets_payload() -> dict:
    """The table the UI shows wherever provider/voice config is displayed."""
    return {
        "tts": {
            "kokoro": [dict(v) for v in KOKORO_VOICES],
            "piper": {"present": _piper_present(), "upstream": [dict(v) for v in PIPER_UPSTREAM],
                      "voice_dir": str(_piper_voice_dir())},
            "goldfinch": [dict(v) for v in GOLDFINCH_VOICES],
        },
        "sources": [KOKORO_SOURCE, PIPER_SOURCE, GOLDFINCH_SOURCE],
    }
