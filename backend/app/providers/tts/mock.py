"""Deterministic mock TTS: short sine bursts per sentence chunk.

Honest label: this is NOT speech. It exists to verify the speak pipeline and
the WebRTC downlink (audible tones in the browser and frame counters in
tools/webrtc_loopback.py). Real voices arrive with the maintainer's engine choice.
"""
from __future__ import annotations

import asyncio
import math
import struct

from ..base import AudioChunk, HealthReport, TTSCap, TTSProvider, VoiceInfo

SR = 16000
BURST_S = 0.06
CHARS_PER_BURST = 10
MAX_BURSTS = 200  # bound a pathological long reply


class MockTTS(TTSProvider):
    name = "mock_tts"
    capabilities = frozenset({TTSCap.STREAMING_AUDIO, TTSCap.VOICE_SELECT})
    consumes_settings: tuple[str, ...] = ()  # tones engine: no knobs are consumed
    freq = 220.0

    def __init__(self) -> None:
        self.synthesized_chars = 0

    async def list_voices(self) -> list[VoiceInfo]:
        return [VoiceInfo(id="tone-220", language="any (tones, not speech)")]

    async def synthesize(self, text, *, voice=None, settings=None):
        bursts = max(1, min(MAX_BURSTS, len(text) // CHARS_PER_BURST))
        for b in range(bursts):
            n = int(BURST_S * SR)
            fade = n // 8
            vals = []
            for i in range(n):
                env = min(1.0, i / fade, (n - i) / fade)  # fade in/out: no clicks
                vals.append(int(9000 * env * math.sin(2 * math.pi * self.freq * (i / SR + b))))
            yield AudioChunk(pcm16=struct.pack(f"<{n}h", *vals), sample_rate=SR)
            self.synthesized_chars += CHARS_PER_BURST
            await asyncio.sleep(0.005)  # slight pacing, mimics a real synth

    async def test(self) -> HealthReport:
        return HealthReport(ok=True, detail="mock tts (tones, not speech)")

    async def shutdown(self) -> None:
        return None
