"""STT provider construction. Only engines explicitly configured (LF_STT_ENGINE)
are built; nothing downloads or transcribes unless the maintainer enables it."""
from __future__ import annotations

import logging

from .base import SegmentSTT

log = logging.getLogger("locfinch.stt")


def build_stt(engine: str, model: str = "") -> SegmentSTT | None:
    engine = (engine or "").strip().lower()
    if not engine or engine == "off":
        return None
    if engine == "mock":
        from .mock import MockSegmentSTT

        return MockSegmentSTT()
    if engine == "faster_whisper":
        from .faster_whisper import FasterWhisperSTT

        return FasterWhisperSTT(model_id=model or "base.en")
    raise ValueError(f"unknown LF_STT_ENGINE {engine!r} (built-ins: mock, faster_whisper)")


__all__ = ["SegmentSTT", "build_stt"]
