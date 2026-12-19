"""Expressive Speech Engine (ADR-036): provider-neutral speech directions.

The LLM is asked to write, inside its SAME answer, tiny brace markers:

  {laugh} {chuckle} {giggle} {sigh} {gasp} {breath} {yawn}   vocalizations
  {e:amused} ...                                             emotion, until end of sentence
  {d:whisper} ...                                            delivery, until end of sentence
  {p:short} {p:thoughtful} {p:dramatic}                      timing beats

The orchestrator turns those into internal placeholders (\u27e6tag\u27e7) which are
part of the speak pipeline ONLY: transcripts, captions and logs always carry
marker-free text (sanitized()). The engine then renders each sentence for the
TTS provider's ADVERTISED capabilities only (TTSProvider.capabilities +
expressive_tags()):

- a provider that advertises TTSCap.EXPRESSIVE with a native tag for a key
  renders it natively (Goldfinch: [laugh] [sigh] [breath] [lipsmack] [throat]);
- keys with no native form get an honest approximation: spoken word forms
  ("Ha, ha!"), real silence for pauses, or volume/speed nudges — never a
  prerecorded audio clip and never a capability claim the provider does not
  have (docs/EXPRESSIVE_SPEECH.md is the source of truth for the maps).
"""
from __future__ import annotations

import numpy as np
import re

from ..providers.base import TTSProvider, TTSCap

VOCALIZATIONS = ("laugh", "chuckle", "giggle", "sigh", "gasp", "breath", "yawn")
EMOTIONS = ("neutral", "amused", "curious", "excited", "empathetic",
            "concerned", "reflective", "reassuring", "frustrated")
DELIVERIES = ("conversational", "whisper", "emphasize", "soft",
              "enthusiastic", "reflective", "slow", "fast")
PAUSES = ("short", "thoughtful", "dramatic")

PO = "\u27e6"  # [[
PC = "\u27e7"  # ]]

MARKER_RE = re.compile(
    r"\{("
    + "|".join(VOCALIZATIONS) +
    "|e:(?:" + "|".join(EMOTIONS) + ")" +
    "|d:(?:" + "|".join(DELIVERIES) + ")" +
    "|p:(?:" + "|".join(PAUSES) + ")" +
    r")\}")

PLACEHOLDER_RE = re.compile(rf"{PO}((?:[edp]:)?[a-z]+){PC}")

# spoken word forms for vocalizations a provider cannot make natively: the TTS
# literally says the words (a spoken laugh rendered as text, never a fake clip).
WORD_FORMS = {"laugh": "Ha, ha!", "chuckle": "Heh.", "giggle": "Hee hee.",
              "gasp": "Huh!", "breath": "Mm.", "sigh": "Mm.", "yawn": ""}
# sigh/breath/yawn have no convincing word form -> become a beat of silence:
SILENCE_FALLBACK = {"sigh", "breath", "yawn"}

PAUSE_MS = {"short": 260, "thoughtful": 550, "dramatic": 900}

# delivery/emotion -> engine-level approximations (speed factor, volume)
SPEED_HINTS = {"slow": 0.9, "reflective": 0.93, "fast": 1.1, "excited": 1.06,
               "enthusiastic": 1.05, "curious": 1.0}
VOLUME_HINTS = {"whisper": 0.45, "soft": 0.6}
EMOTION_SPEED = {"excited": 1.05, "reflective": 0.94, "frustrated": 1.02,
                 "concerned": 0.97}

INTERNAL_RATE = 16_000


def normalize(text: str) -> str:
    """LLM brace markers -> internal placeholders; unknown braces stay literal."""
    return MARKER_RE.sub(lambda m: f"{PO}{m.group(1)}{PC}", text)


def sanitized(text: str) -> str:
    """Display text with placeholders/markers removed (what the UI shows)."""
    out = PLACEHOLDER_RE.sub("", text)
    out = MARKER_RE.sub("", out)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def display_fragment(text: str) -> str:
    """Display text for ONE streamed delta: markers removed, spacing left alone.

    This is `sanitized()` without the strip, and the strip is the whole point:
    a model's answer arrives as fragments like "Hello" / " there" / ", I am
    Claude.", and a per-fragment strip glued them into "Hellothere, I am
    Claude." on the Voice page — and the interrupted path saved that glued form
    into the conversation (review P1, 0.4.1). A whole message still goes through
    `sanitized()`, which is where trimming belongs.

    Runs of spaces are still closed up, but only *between* two non-space
    characters, so removing a marker never leaves a hole in the middle of a
    sentence while the space that straddles a fragment boundary survives.
    """
    out = PLACEHOLDER_RE.sub("", text)
    out = MARKER_RE.sub("", out)
    return re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", out)


def _native_tags(provider: TTSProvider) -> dict:
    """The provider instance's own expressive surface (never a table)."""
    expressive = TTSCap.EXPRESSIVE in {str(c) for c in provider.capabilities}
    return provider.expressive_tags() if expressive else {}


def _vocal_action(key: str, native: dict) -> tuple[str, str]:
    """Single source of truth for how a vocalization renders:
    ("native", tag) | ("silence", "") | ("word", spoken form). render(),
    expression_support() and marker_report() all go through this, so the
    endpoint can never drift from what the pipeline actually does."""
    if key in native:
        return ("native", native[key])
    if key in SILENCE_FALLBACK:
        return ("silence", "")
    return ("word", WORD_FORMS.get(key, ""))


def render(text: str, provider: TTSProvider, *,
           voice: str | None = None) -> list[tuple[str | None, dict, int]]:
    """Split one sentence into segments for the worker:

    (provider_text, settings, pause_after_ms) — provider_text None means the
    segment exists only for its pause/silence effect. Per-provider settings
    carry only keys the adapter consumes (goldfinch: speed; kokoro: speed).
    """
    native = _native_tags(provider)
    segs: list[tuple[str | None, dict, int]] = []
    cur: list[str] = []
    settings: dict = {}
    pause_after = 0

    def flush(extra_pause: int) -> None:
        nonlocal cur, settings, pause_after
        txt = "".join(cur).strip()
        if txt or extra_pause:
            segs.append((txt or None, dict(settings), extra_pause))
        cur, settings, pause_after = [], {}, 0

    # attribute state applies from the marker to end of sentence
    for tok in _tokens(text):
        kind, key = tok
        if kind == "text":
            cur.append(key)
        elif kind == "vocal":
            how, val = _vocal_action(key, native)
            if how == "native":
                cur.append(f" {val} ")
            elif how == "silence":
                # sigh/breath -> a real beat of silence (truthful, no fake audio)
                flush(PAUSE_MS["short"])
            else:
                word = val
                if word:
                    cur.append(f" {word} ")
                else:
                    flush(PAUSE_MS["short"])
        elif kind == "pause":
            flush(PAUSE_MS[key])
        elif kind == "emotion":
            s = EMOTION_SPEED.get(key)
            if s is not None:
                settings["speed"] = min(settings.get("speed", 1.0) * s, 1.2)
        elif kind == "delivery":
            s = SPEED_HINTS.get(key)
            if s is not None:
                settings["speed"] = min(settings.get("speed", 1.0) * s, 1.2)
            v = VOLUME_HINTS.get(key)
            if v is not None:
                settings["volume"] = min(settings.get("volume", 1.0), v)
    flush(0)
    return segs


def _tokens(text: str):
    """Yield ('text', str) / ('vocal'|'pause'|'emotion'|'delivery', key)."""
    out = []
    last = 0
    for m in PLACEHOLDER_RE.finditer(text):
        if m.start() > last:
            out.append(("text", text[last:m.start()]))
        tag = m.group(1)
        if tag.startswith("e:"):
            out.append(("emotion", tag[2:]))
        elif tag.startswith("d:"):
            out.append(("delivery", tag[2:]))
        elif tag.startswith("p:"):
            out.append(("pause", tag[2:]))
        else:
            out.append(("vocal", tag))
        last = m.end()
    if last < len(text):
        out.append(("text", text[last:]))
    return out


def pcm_scale(pcm16: bytes, factor: float) -> bytes:
    """Volume approximation on s16le mono frames."""
    a = np.frombuffer(pcm16, dtype="<i2")
    return (np.clip(a * factor, -32767, 32767)).astype("<i2").tobytes()


# --- honest support surface (GET /speech/expressions + lab marker report) ----
# These read the SAME mapping render() uses (_vocal_action, the hint tables),
# so the endpoint reports exactly what the pipeline will do — never a promise.


def describe_directive(key: str, native: dict) -> dict:
    """One directive key -> {kind, substitute}: what render() really does.
    kind: native | approximated | unavailable."""
    if key in VOCALIZATIONS:
        how, val = _vocal_action(key, native)
        if how == "native":
            return {"kind": "native", "substitute": f"provider tag {val}"}
        if how == "silence":
            return {"kind": "approximated",
                    "substitute": f"{PAUSE_MS['short']} ms of real silence"}
        if val:
            return {"kind": "approximated", "substitute": f'spoken words "{val}"'}
        return {"kind": "unavailable", "substitute": "none"}
    if key.startswith("e:"):
        s = EMOTION_SPEED.get(key[2:])
        if s is not None:
            return {"kind": "approximated", "substitute": f"speed x{s}"}
        return {"kind": "unavailable",
                "substitute": "none (the model's own wording carries it)"}
    if key.startswith("d:"):
        parts = []
        s = SPEED_HINTS.get(key[2:])
        if s is not None:
            parts.append(f"speed x{s}")
        v = VOLUME_HINTS.get(key[2:])
        if v is not None:
            parts.append(f"volume x{v}")
        if parts:
            return {"kind": "approximated", "substitute": ", ".join(parts)}
        return {"kind": "unavailable",
                "substitute": "none (the model's own wording carries it)"}
    if key.startswith("p:"):
        ms = PAUSE_MS.get(key[2:])
        if ms is not None:
            return {"kind": "approximated", "substitute": f"{ms} ms of real silence"}
    return {"kind": "unavailable", "substitute": "none"}


def expression_support(provider: TTSProvider) -> dict:
    """Full engine-key report for one provider instance (the route wraps it)."""
    native = _native_tags(provider)
    engines: dict = {}
    for v in VOCALIZATIONS:
        engines[v] = describe_directive(v, native)
    for fam, keys, prefixed in (("emotion", EMOTIONS, "e:"),
                                ("delivery", DELIVERIES, "d:")):
        per = {k: describe_directive(f"{prefixed}{k}", native) for k in keys}
        kinds = {e["kind"] for e in per.values()}
        engines[fam] = {
            "kind": ("native" if any(t.startswith(prefixed) for t in native.values())
                     else "approximated" if kinds - {"unavailable"} else "unavailable"),
            "substitute": " | ".join(sorted({e["substitute"] for e in per.values()
                                            if e["kind"] != "unavailable"})) or "none",
            "per_value": per,
        }
    engines["pauses"] = {
        "kind": "native" if any(t.startswith("p:") for t in native.values())
              else "approximated",
        "substitute": "real silence beats",
        "per_value": {k: describe_directive(f"p:{k}", native) for k in PAUSES},
    }
    return {
        "provider": {"name": provider.name,
                     "capabilities": sorted(str(c) for c in provider.capabilities)},
        "expressive_capable": bool({str(c) for c in provider.capabilities}
                                   & {TTSCap.EXPRESSIVE}),
        "provider_tags": dict(native),  # verbatim, what the provider itself claims
        "marker_style": "braces",
        "marker_hint": ("the studio sends braces ({laugh} {e:...} {d:...} {p:...}) in "
                        "plain text; native provider markup is inserted by the engine, "
                        "never typed by the user"),
        "engines": engines,
    }


def marker_report(text: str, provider: TTSProvider) -> list[dict]:
    """Per marker in `text` (braces or placeholders), IN ORDER: the substitute
    render() will use — so the lab UI can state, per expression, what happened."""
    native = _native_tags(provider)
    out: list[dict] = []
    for m in PLACEHOLDER_RE.finditer(normalize(text)):
        d = describe_directive(m.group(1), native)
        out.append({"marker": "{" + m.group(1) + "}", **d})
    return out


# --- LLM side: preset instructions and split-marker handling -----------------

PARTIAL_RE = re.compile(r"\{(?:[edp]:)?[a-z]{0,12}$")

PRESET_FLAGS = {  # which marker families each preset lets the model use
    "natural": {"vocal": "sparse", "fillers": True, "emotion": False,
                "delivery": False, "pause": "short"},
    "expressive": {"vocal": "yes", "fillers": True, "emotion": True,
                   "delivery": True, "pause": "all"},
    "professional": {"vocal": "no", "fillers": False, "emotion": False,
                     "delivery": False, "pause": "no"},
}
DEFAULT_CUSTOM_FLAGS = {"vocal": "sparse", "fillers": True, "emotion": True,
                        "delivery": True, "pause": "short"}


def flags_for(style: str, custom_json: str) -> dict:
    import json

    if style != "custom":
        return PRESET_FLAGS.get(style, PRESET_FLAGS["natural"])
    try:
        doc = json.loads(custom_json) if custom_json.strip() else {}
    except ValueError:
        doc = {}
    out = dict(DEFAULT_CUSTOM_FLAGS)
    for k in out:
        if k in doc:
            out[k] = doc[k]
    return out


def validate_custom(custom_json: str) -> dict:
    """Custom flags with a strict shape — raises ValueError with UI-readable
    words so PUT /speech can answer 422 instead of accepting nonsense."""
    import json

    try:
        doc = json.loads(custom_json) if custom_json.strip() else {}
    except ValueError as exc:
        raise ValueError(f"custom flags must be valid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError("custom flags must be a JSON object, not a list or value")
    allowed = {"vocal": ("yes", "sparse", "no"), "fillers": None,
               "emotion": None, "delivery": None, "pause": ("no", "short", "all")}
    for k, v in doc.items():
        if k not in allowed:
            raise ValueError(f"unknown flag {k!r} (allowed: "
                             + ", ".join(sorted(allowed)) + ")")
        want = allowed[k]
        if want is None:
            if not isinstance(v, bool):
                raise ValueError(f"flag {k!r} must be true or false")
        elif not isinstance(v, str) or v not in want:
            raise ValueError(f"flag {k!r} must be one of {want}")
    return flags_for("custom", json.dumps(doc))


def style_prompt(style: str, custom_json: str) -> str:
    """The system-prompt block that teaches the LLM the marker vocabulary for
    its preset. Sent in the SAME generation: no extra LLM call (ADR-036)."""
    f = flags_for(style, custom_json)
    if f["vocal"] == "no" and not f["fillers"] and f["pause"] == "no":
        return ("Speech directions: do NOT use any {markers} in your answer. "
                "Write plain, professional prose only.")
    vocab = []
    if f["vocal"] != "no":
        vocab.append("{laugh} {chuckle} {giggle} {sigh} {gasp} {breath} {yawn}")
    if f["emotion"]:
        vocab.append("{e:...} one of {e:amused} {e:curious} {e:excited} "
                     "{e:empathetic} {e:concerned} {e:reflective} {e:reassuring} {e:frustrated}")
    if f["delivery"]:
        vocab.append("{d:...} one of {d:whisper} {d:soft} {d:enthusiastic} "
                     "{d:reflective} {d:slow} {d:fast}")
    if f["pause"] != "no":
        pauses = ("{p:short} {p:thoughtful} {p:dramatic}"
                  if f["pause"] == "all" else "{p:short}")
        vocab.append(pauses)
    lines = [
        "You are heard through a text-to-speech voice, so answer for the EAR:",
        "short sentences, spoken cadence, contractions.",
    ]
    if f["fillers"]:
        lines.append("Occasional spoken fillers are fine (well, hmm, right, you know) but do not overuse them.")
    if vocab:
        lines.append(f"You MAY steer delivery with tiny inline markers — {', '.join(vocab)}.")
        if f["vocal"] == "sparse":
            lines.append("Use vocalizations only when the moment genuinely fits — at most one per answer, "
                         "and only if reacting with sound is natural.")
        elif f["vocal"] == "yes":
            lines.append("Use vocalizations when genuinely laughing/sighing fits, at most 2 per answer; "
                         "never sprinkle them for decoration.")
        if f["emotion"]:
            lines.append("Set at most ONE {e:...} per answer, at its start.")
        lines.append("Markers are not shown to the listener; never explain them.")
    return "\n".join(lines)


def split_partial(normalized: str) -> tuple[str, str]:
    """Return (safe_text, held_partial) so a marker split across two deltas is
    only normalized once its tail arrives."""
    m = PARTIAL_RE.search(normalized)
    if not m:
        return normalized, ""
    return normalized[:m.start()], m.group(0)


def to_braces(text: str) -> str:
    """Placeholders back to brace markers (for conversation history: the model
    sees its own marker style on later turns)."""
    return PLACEHOLDER_RE.sub(lambda m: "{" + m.group(1) + "}", text)
