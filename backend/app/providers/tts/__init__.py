"""TTS provider construction. Nothing synthesizes unless LF_TTS_ENGINE is set.

Built engines: "mock" (220 Hz tones, plumbing only — never presented as speech),
"piper" (local weights, LF_TTS_ENGINE=piper) and "kokoro" (a Kokoro-FastAPI
server the maintainer runs elsewhere, LF_TTS_ENGINE=kokoro + LF_TTS_BASE_URL).
The downlink and speak pipeline are engine-agnostic and verified against both
real engines. The default stays empty until the maintainer picks one.
"""
from __future__ import annotations

from ..base import TTSProvider


def build_tts(engine: str, *, voice: str = "", voice_dir: str = "",
              base_url: str = "", model: str = "", defaults: dict | None = None) -> TTSProvider | None:
    engine = (engine or "").strip().lower()
    if not engine or engine == "off":
        return None
    if engine == "mock":
        from .mock import MockTTS

        return MockTTS()
    if engine == "piper":
        from pathlib import Path

        from ...config import get_settings
        from .piper import PiperTTS

        # A blank voice_dir means the data dir, not a folder relative to wherever
        # the process happened to start. In a container the working directory is
        # baked into the image, so a weight fetched there is gone the next time the
        # image is rebuilt; the data dir is the volume that survives. config.py
        # documents `<data_dir>/tts-voices` as this default (ADR-065).
        return PiperTTS(voice, Path(voice_dir) if voice_dir
                        else Path(get_settings().data_dir) / "tts-voices")
    if engine == "kokoro":
        from .kokoro import KokoroTTS

        if not base_url:
            raise ValueError("LF_TTS_BASE_URL must point at the Kokoro server "
                             "when LF_TTS_ENGINE=kokoro")
        return KokoroTTS(base_url, voice=voice, model=model or "kokoro")
    if engine == "goldfinch":
        from .goldfinch import GoldfinchTTS

        # `defaults` (speed/steps/seed/pause stored on a provider card) reaches
        # only this engine: its stream() is the one with those dials, and no
        # other engine's configuration spec offers a field it cannot consume.
        return GoldfinchTTS(voice, defaults=defaults)
    raise ValueError(f"unknown LF_TTS_ENGINE {engine!r} (built-ins: mock, piper, "
                     "kokoro, goldfinch)")


__all__ = ["TTSProvider", "build_tts"]
