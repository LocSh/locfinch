"""Speech & Expressiveness settings + Speech Laboratory (ADR-036).

Honesty rules for the GET surface: capability indicators are computed from what
each provider instance ACTUALLY advertises (TTSProvider.capabilities plus its
expressive_tags() map) — never from a hand-copied table. A family is "native"
only when that provider has a tag for it; everything else is labeled
"approximation" (what the engine will really do: word forms, silence beats,
speed/volume nudges) or "none". The mock engine keeps its tones-not-speech
label everywhere.

POST /speech/lab synthesizes through the SAME engine+render path the live
pipeline uses (sentence splitting, native tags or approximations, pause
silence, volume scaling) and reports measured timings — nothing is estimated.
"""
from __future__ import annotations

import base64
import contextlib
import json
import re
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.expressive import DELIVERIES, EMOTIONS, PAUSE_MS, PAUSES
from ..core.expressive import VOCALIZATIONS, flags_for, normalize, render, pcm_scale
from ..core.expressive import style_prompt, validate_custom
from ..core.expressive import MARKER_RE, expression_support, marker_report, sanitized
from ..core.providercfg import ProviderConfig, ProviderConfigDoc, SPEC
from ..providers.base import TTSCap
from ..providers.failures import scrub_secrets
from .auth import require_admin

router = APIRouter(prefix="/speech", tags=["speech"],
                   dependencies=[Depends(require_admin)])

STYLE_CHOICES = ("natural", "expressive", "professional", "custom")
INTERNAL_RATE = 16_000
LAB_MAX_CHARS = 600
LAB_MAX_AUDIO_S = 30.0


def _class_report(provider) -> dict:
    """Capability classes per directive family, from the instance itself."""
    expressive = TTSCap.EXPRESSIVE in {str(c) for c in provider.capabilities}
    tags = provider.expressive_tags() if expressive else {}
    native_vocal = [v for v in VOCALIZATIONS if v in tags]
    approx_vocal = [v for v in VOCALIZATIONS if v not in tags]
    native_prefix = {p for k in tags for p in ("e:", "d:", "p:") if k.startswith(p)}

    def fam(name: str, native: bool, approx_note: str) -> dict:
        return {"native": native, "approximation": not native,
                "note": ("provider tag" if native else approx_note)}

    return {
        "expressive_capable": expressive,
        "expressive_tags": tags,
        "vocalization": {
            "native": native_vocal, "approximation": approx_vocal, "none": [],
            "note": ("native tag" if expressive else "spoken word forms / silence beats"),
        },
        "fillers": fam("fillers", True,
                       "fillers are ordinary words — any text engine says them"),
        "emotion": fam("emotion", "e:" in native_prefix,
                       "speed nudge + the model's own wording; not an acoustic style"),
        "delivery": fam("delivery", "d:" in native_prefix,
                        "speed/volume nudges (whisper = softer, fast = quicker)"),
        "timing": fam("timing", "p:" in native_prefix,
                      "real silence beats (260/550/900 ms)"),
    }


def _provider_brief(provider) -> dict:
    return {"name": provider.name,
            "capabilities": sorted(str(c) for c in provider.capabilities),
            "report": _class_report(provider)}


class SpeechPatch(BaseModel):
    style: str
    custom: str = ""


@router.get("")
async def speech_status(request: Request) -> dict:
    """Current preset + what every configured TTS engine can actually do."""
    st = request.app.state
    cfg = getattr(st, "speech_cfg", {"style": "natural", "custom": ""})
    out = {"style": cfg["style"], "custom": cfg.get("custom", ""),
           "flags": flags_for(cfg["style"], cfg.get("custom", "")),
           "style_prompt_preview": style_prompt(cfg["style"], cfg.get("custom", "")),
           "engines": []}
    seen: set[str] = set()
    for c in await st.provider_cfg.list("tts"):
        inst = await st.provider_cfg._instance(c)  # noqa: SLF001 (same store)
        if inst is None:
            out["engines"].append({"id": c.id, "name": c.name,
                                   "provider_type": c.doc.provider_type,
                                   "selected": c.selected, "buildable": False,
                                   "error": "cannot build (see providers page)"})
            continue
        seen.add(c.id)
        out["engines"].append({"id": c.id, "name": c.name,
                               "provider_type": c.doc.provider_type,
                               "selected": c.selected,
                               "last_test": c.last_test, **_provider_brief(inst)})
    if st.tts is not None and getattr(st, "tts_cfg_id", None) not in seen:
        # the env-level engine (LF_TTS_ENGINE) when no saved config backs it
        out["engines"].append({"id": "env", "name": st.tts.name,
                               "provider_type": st.tts.name, "selected": True,
                               "last_test": None, **_provider_brief(st.tts)})
    return out


@router.put("")
async def put_speech(request: Request, patch: SpeechPatch) -> dict:
    """Change the speech preset (applies to turns that start after saving)."""
    st = request.app.state
    if patch.style not in STYLE_CHOICES:
        raise HTTPException(422, f"style must be one of {STYLE_CHOICES}")
    try:
        flags = validate_custom(patch.custom) if patch.style == "custom" else None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cfg = {"style": patch.style, "custom": patch.custom}
    st.speech_cfg = cfg
    await st.db.execute(
        "INSERT INTO app_settings (key, value, updated_at) VALUES ('speech', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
        "updated_at = excluded.updated_at",
        (json.dumps(cfg), datetime.now(timezone.utc).isoformat()),
    )
    return {"style": cfg["style"], "custom": cfg["custom"],
            "flags": flags if flags else flags_for(cfg["style"], cfg["custom"])}


class LabBody(BaseModel):
    text: str = Field(min_length=1, max_length=LAB_MAX_CHARS)
    config_id: str | None = None   # a saved TTS configuration; default: live engine
    voice: str | None = None
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    # knobs only the goldfinch (flockspeech) adapter consumes; asking for one
    # this engine ignores answers 422 with words, never a silent no-op:
    steps: int | None = Field(default=None, ge=1, le=50)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    pause: float | None = Field(default=None, ge=0.0, le=1.0)  # provider's own inter-sentence beat (s)


@router.get("/expressions")
async def speech_expressions(request: Request, config_id: str | None = None) -> dict:
    """What the ACTIVE TTS engine (or one saved configuration) can really
    express, per engine key (laugh/chuckle/giggle/sigh/gasp/breath/yawn,
    emotion, delivery, pauses): kind = native | approximated | unavailable plus
    the exact substitute (word form, silence ms, speed/volume factor, none).
    Computed from the provider instance through the SAME mapping render() uses
    (core/expressive.expression_support) — never a hand-written table.
    Studio must send braces: native provider tags are inserted by the engine."""
    st = request.app.state
    if config_id:
        c = await st.provider_cfg.get_any(config_id)
        if c is None or c.kind != "tts":
            raise HTTPException(404, f"no TTS configuration named {config_id!r}")
        provider = await st.provider_cfg._instance(c)  # noqa: SLF001 (same store)
        if provider is None:
            raise HTTPException(404, "that configuration cannot be built")
    else:
        provider = st.tts
        if provider is None:
            raise HTTPException(
                400, "no active TTS engine to report on: select a Text-to-Speech "
                     "configuration on the AI Providers page first")
    return expression_support(provider)


@router.post("/lab")
async def lab_speak(request: Request, body: LabBody) -> dict:
    """Say `text` through the expressiveness path the live pipeline uses, with
    measured timings. Markers in the text ({laugh}, {p:dramatic}, ...) are
    honored natively or honestly approximated by the chosen engine."""
    st = request.app.state
    provider = None
    label = "live TTS engine"
    if body.config_id:
        c = await st.provider_cfg.get_any(body.config_id)
        if c is None or c.kind != "tts":
            raise HTTPException(404, f"no TTS configuration named {body.config_id!r}")
        provider = await st.provider_cfg._instance(c)  # noqa: SLF001 (same store)
        label = c.name
    else:
        provider = st.tts
    if provider is None:
        raise HTTPException(400,
                            "no TTS engine to speak with: select a Text-to-Speech "
                            "configuration on the AI Providers page first")
    try:
        provider.synthesize  # exists on every adapter
    except AttributeError:
        raise HTTPException(500, "adapter missing synthesize") from None

    # knob honesty: expose only what THIS adapter's stream call consumes.
    # speed multiplies the render's own nudges; steps/seed/pause are the
    # goldfinch (flockspeech) knobs. A knob the engine ignores answers 422
    # with words — the UI can never offer a control that lies.
    consumes = tuple(getattr(provider, "consumes_settings", ()))
    requested = {"speed": body.speed != 1.0, "steps": body.steps is not None,
                 "seed": body.seed is not None, "pause": body.pause is not None}
    refused = [k for k, on in requested.items() if on and k not in consumes]
    if refused:
        raise HTTPException(
            422, f"this engine does not consume {', '.join(sorted(refused))}"
                 f" (it supports: {', '.join(consumes) or 'none of speed/steps/seed/pause'})")
    knobs = {k: ("requested+applied" if requested[k] and k in consumes
                 else "available, not set" if k in consumes
                 else "not consumed by this engine")
             for k in ("speed", "steps", "seed", "pause")}

    normalized = normalize(body.text)
    segments = render(normalized, provider)
    pcm = bytearray()
    t0 = time.monotonic()
    ttfa_ms: int | None = None
    chunks = 0
    truncated = False
    try:
        for seg_text, seg_settings, pause_ms in segments:
            if seg_text:
                settings = dict(seg_settings)
                if body.speed != 1.0:
                    settings["speed"] = round(settings.get("speed", 1.0) * body.speed, 3)
                if body.steps is not None:
                    settings["steps"] = body.steps
                if body.seed is not None:
                    settings["seed"] = body.seed
                if body.pause is not None:
                    settings["pause"] = body.pause
                agen = provider.synthesize(seg_text, voice=body.voice,
                                           settings=settings)
                async for chunk in agen:
                    if ttfa_ms is None:
                        ttfa_ms = round((time.monotonic() - t0) * 1000)
                    data = chunk.pcm16
                    vol = seg_settings.get("volume")
                    if vol is not None:
                        data = pcm_scale(data, vol)
                    pcm += data
                    chunks += 1
                    if len(pcm) / (INTERNAL_RATE * 2) > LAB_MAX_AUDIO_S:
                        truncated = True
                        break
                if truncated:
                    break
            if pause_ms and not truncated:
                pcm += b"\x00" * (pause_ms * INTERNAL_RATE * 2 // 1000)
            if truncated:
                break
    except Exception as exc:  # provider died mid-stream: honest report
        # Scrubbed, not because the adapter writes secrets — provider_body already
        # flattened what it quotes — but because a transport exception's own text
        # contains the request URL, and this string is what the browser is shown.
        raise HTTPException(502, f"TTS provider failed: {scrub_secrets(str(exc))}") from exc

    wall_ms = round((time.monotonic() - t0) * 1000)
    audio_s = round(len(pcm) / (INTERNAL_RATE * 2), 3)
    wav = _wav16(pcm, INTERNAL_RATE)
    mr = marker_report(body.text, provider)
    unknown = [b for b in re.findall(r"\{[^{}\n]{1,16}\}", body.text)
               if not MARKER_RE.fullmatch(b)]
    return {
        "audio_b64": base64.b64encode(wav).decode(),
        "sample_rate": INTERNAL_RATE,
        "metrics": {
            "ttfa_ms": ttfa_ms, "wall_ms": wall_ms, "audio_s": audio_s,
            "rtf": round(wall_ms / 1000 / audio_s, 3) if audio_s else None,
            "chunks": chunks, "truncated": truncated,
        },
        "provider": {"label": label, **_provider_brief(provider)},
        "segments": [{"text": t, "pause_after_ms": p} for t, _, p in segments],
        # honest per-marker surface (ADR-039): what substitute each marker
        # really got, the marker-free transcript copy (what the transcript/
        # caption/log path shows) and which knobs this engine consumed:
        "marker_report": mr,
        "transcript": sanitized(body.text),
        "knobs": knobs,
        "note": ("unrecognized braces stay plain text: " + ", ".join(dict.fromkeys(unknown))
                 if unknown else ""),
    }


class VoiceProbe(BaseModel):
    """The fields of a TTS card that has not been saved yet (ADR-064).

    Only what decides a voice list is accepted. Nothing here is stored: the
    `api_key` is used once against the endpoint it belongs to and never echoed
    back or written to disk."""
    provider_type: str
    endpoint: str = ""
    model: str = ""
    voice: str = ""
    voice_dir: str = ""
    api_key: str = ""


def _voice_rows(voices: list) -> list[dict]:
    return [{"id": v.id, "language": v.language} for v in voices]


@router.post("/voices")
async def probe_voices(request: Request, body: VoiceProbe) -> dict:
    """Voices a TTS provider answers with, from fields that are not a saved card
    yet — the set-up wizard asks before the card exists (ADR-064).

    A throwaway adapter is built from the same factory the cards use, asked once,
    and shut down; it never enters the instance cache, so it cannot be mistaken
    for a running engine nor keep a voice weight loaded. The endpoint is contacted
    exactly as it would be once the card is saved (this route needs the admin
    token, like every other provider surface).

    An empty list is an honest answer, with a note saying why: some engines
    cannot enumerate their voices, and the voice field may still name one."""
    st = request.app.state
    if body.provider_type not in SPEC["tts"]:
        raise HTTPException(404, f"no TTS provider type {body.provider_type!r}")
    cfg = ProviderConfig(
        id="probe", kind="tts", name="probe",
        doc=ProviderConfigDoc(
            provider_type=body.provider_type,
            endpoint=body.endpoint or None, model=body.model or None,
            voice=body.voice or None, voice_dir=body.voice_dir or None,
        ),
    )
    inst = None
    try:
        inst = st.provider_cfg._build(cfg, body.api_key)  # noqa: SLF001 (same store)
        voices = await inst.list_voices()
    except KeyError as exc:
        return {"voices": [], "note": f"a field that provider needs is still blank: {exc}"}
    except Exception as exc:
        return {"voices": [], "note": f"listing failed: {scrub_secrets(str(exc))}"}
    finally:
        if inst is not None:
            with contextlib.suppress(Exception):
                await inst.shutdown()
    return {"voices": _voice_rows(voices), "note": ""}


@router.get("/voices/{config_id}")
async def lab_voices(request: Request, config_id: str) -> dict:
    """Voices offered by a TTS engine that is configured: by saved card id, or by
    the literal id "env" for the engine this process started with (ADR-064 — the
    engine list prints that id, so asking it for voices must answer).
    Empty = the engine does not enumerate them; the voice field may still name one."""
    st = request.app.state
    if config_id == "env":
        inst = st.tts
        if inst is None:
            raise HTTPException(404, "no engine is running from the environment")
    else:
        c = await st.provider_cfg.get_any(config_id)
        if c is None or c.kind != "tts":
            raise HTTPException(404, f"no TTS configuration named {config_id!r}")
        inst = await st.provider_cfg._instance(c)  # noqa: SLF001 (same store)
        if inst is None:
            raise HTTPException(404, "that configuration cannot be built")
    try:
        voices = await inst.list_voices()
    except Exception as exc:
        return {"voices": [], "note": f"listing failed: {scrub_secrets(str(exc))}"}
    return {"voices": _voice_rows(voices), "note": ""}


async def load_speech_cfg(db, settings) -> dict:
    """Runtime speech preset: env defaults, overridden by the saved row."""
    cfg = {"style": settings.speech_style, "custom": settings.speech_custom}
    row = await db.fetchone("SELECT value FROM app_settings WHERE key = 'speech'")
    if row:
        try:
            saved = json.loads(row["value"])
            if saved.get("style") in STYLE_CHOICES:
                cfg = {"style": saved["style"], "custom": str(saved.get("custom", ""))}
                validate_custom(cfg["custom"])
        except (ValueError, TypeError):
            pass  # corrupted row -> env defaults
    return cfg


def _wav16(pcm: bytes, rate: int) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(pcm))
    return buf.getvalue()
