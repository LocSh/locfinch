"""faster-whisper segment adapter (BATCH transcription, honestly labeled).

Not streaming: a transcript appears ~0.3-0.5 s after a speech segment ends
(measured on the maintainer's machine). Requires the optional package:
    pip install faster-whisper
and downloads its model weights on first use (from Hugging Face). Enable
with LF_STT_ENGINE=faster_whisper (default off; engine choice is the maintainer's).

The maintainer reported transcripts inventing speech that was never said
("Okay. Okay. All right. ... Bye. Bye. Bye...") — the well-known Whisper
silence/noise hallucination: a VAD-gated segment of background noise or a
faint breath is decoded into plausible-looking text, and default decoding
feeds that text back into the next window (the cascade). This adapter now
ships tightened decoding defaults (ADR-038) and a pure transcript guard
(accept_segment) that drops the segments behind the loop:

  * a segment whose no_speech_prob says "this is not speech",
  * a segment whose avg_logprob is too low (not confident what it heard),
  * a segment whose text compresses too well (word-loop artifacts),
  * audio shorter than min_segment_duration_s,
  * a segment repeating the previously accepted segment,
  * a segment containing a repeated cycle of <= 3 words, 3+ times.

Every drop is logged at INFO with its reason; the running count is kept on
the instance (rejected_segments) and stated in the connection-test detail,
so diagnostics report the truth. When everything is rejected the transcript
is "" — the pipeline treats that as no speech, not a fake turn.
"""
from __future__ import annotations

import asyncio
import logging
import re

import numpy as np

from .base import SegmentSTT
from ..base import HealthReport

log = logging.getLogger("locfinch.stt.faster_whisper")

MAX_SEGMENT_SECONDS = 120.0  # safety bound: VAD caps segments, but never feed unbounded audio
MIN_SEGMENT_DURATION_S = 0.30  # audio shorter than this is not a word — skip before decoding

# Shipped decoding defaults (provider instance settings, not env knobs — see
# docs/CONFIG.md "Not set by environment" and ADR-038). condition_on_previous_text
# False is the single biggest cause of the hallucination cascade: it stops a made-up
# sentence from seeding the prompt for the next window. log_prob_threshold -0.6 is
# stricter than the library default; the others match it but are exposed for tuning.

_norm = re.compile(r"[^a-z0-9\s]+")


def _norm_words(text: str) -> tuple[str, ...]:
    """Lower-case words with punctuation stripped (case/punctuation don't mask a loop)."""
    return tuple(_norm.sub(" ", text.lower()).split())


def _has_repeated_cycle(words: tuple[str, ...]) -> int:
    """Cycle length (1-3) if the words repeat a cycle of <= 3 words 3+ times, else 0."""
    for n in (1, 2, 3):
        for i in range(len(words) - 3 * n + 1):
            w = words[i:i + n]
            if words[i + n:i + 2 * n] == w and words[i + 2 * n:i + 3 * n] == w:
                return n
    return 0


def accept_segment(
    text: str,
    *,
    no_speech_prob: float,
    avg_logprob: float,
    compression_ratio: float,
    duration_s: float,
    prev_text: str = "",
    no_speech_threshold: float = 0.6,
    log_prob_threshold: float = -0.6,
    compression_ratio_threshold: float = 2.4,
    min_duration_s: float = MIN_SEGMENT_DURATION_S,
) -> tuple[bool, str]:
    """Pure transcript guard: (accept, reason). Accept -> reason "".

    Decisions use only the fields Whisper itself reports (no_speech_prob,
    avg_logprob, compression_ratio), the segment duration, and the text —
    no hidden state — so unit tests can drive it with synthetic inputs.
    prev_text is the previously ACCEPTED segment's text (duplicate rule).
    Thresholds default to the shipped instance defaults.
    """
    if duration_s < min_duration_s:
        return False, f"shorter than {min_duration_s:.2f} s"
    if no_speech_prob > no_speech_threshold:
        return False, f"no_speech_prob {no_speech_prob:.2f} > {no_speech_threshold}"
    if avg_logprob < log_prob_threshold:
        return False, f"avg_logprob {avg_logprob:.2f} < {log_prob_threshold}"
    if compression_ratio > compression_ratio_threshold:
        return False, f"compression_ratio {compression_ratio:.2f} > {compression_ratio_threshold}"
    words = _norm_words(text)
    if not words:
        return False, "empty after normalization"
    if prev_text and words == _norm_words(prev_text):
        return False, "duplicate of previous segment"
    cycle = _has_repeated_cycle(words)
    if cycle:
        return False, f"repeated {cycle}-word cycle x3"
    return True, ""


class FasterWhisperSTT(SegmentSTT):
    name = "faster_whisper"
    capabilities = frozenset()
    is_streaming = False  # explicit: batch segment transcription, nothing more

    def __init__(self, model_id: str = "base.en", compute_type: str = "int8", *,
                 vad_filter: bool = True,
                 condition_on_previous_text: bool = False,
                 no_speech_threshold: float = 0.6,
                 log_prob_threshold: float = -0.6,
                 compression_ratio_threshold: float = 2.4,
                 beam_size: int = 2,
                 temperature: tuple[float, ...] = (0.0, 0.2),
                 min_segment_duration_s: float = MIN_SEGMENT_DURATION_S) -> None:
        self.model_id = model_id
        self.compute_type = compute_type
        self.vad_filter = vad_filter
        self.condition_on_previous_text = condition_on_previous_text
        self.no_speech_threshold = no_speech_threshold
        self.log_prob_threshold = log_prob_threshold
        self.compression_ratio_threshold = compression_ratio_threshold
        self.beam_size = beam_size
        self.temperature = tuple(temperature)
        self.min_segment_duration_s = min_segment_duration_s
        self.rejected_segments = 0  # honest counter: guard drops since the instance was built
        self._model = None
        self._lock = asyncio.Lock()

    def _decode_opts(self) -> dict:
        return {
            "vad_filter": self.vad_filter,
            "condition_on_previous_text": self.condition_on_previous_text,
            "no_speech_threshold": self.no_speech_threshold,
            "log_prob_threshold": self.log_prob_threshold,
            "compression_ratio_threshold": self.compression_ratio_threshold,
            "beam_size": self.beam_size,
            "temperature": self.temperature,
        }

    async def _get_model(self):
        if self._model is None:
            async with self._lock:
                if self._model is None:
                    from faster_whisper import WhisperModel  # optional dep

                    # model load (incl. first-run download) off the event loop
                    self._model = await asyncio.to_thread(
                        WhisperModel, self.model_id, device="cpu",
                        compute_type=self.compute_type,
                    )
                    log.info("faster-whisper model %s loaded (%s, cpu)",
                             self.model_id, self.compute_type)
        return self._model

    async def transcribe(self, pcm16_mono_16k: bytes) -> str:
        model = await self._get_model()
        samples = len(pcm16_mono_16k) // 2
        max_samples = int(MAX_SEGMENT_SECONDS * 16000)
        if samples > max_samples:
            log.warning("stt segment too long (%.0f s), truncating", samples / 16000)
            pcm16_mono_16k = pcm16_mono_16k[: max_samples * 2]
            samples = max_samples
        if samples / 16000 < self.min_segment_duration_s:
            log.info("stt skipped segment shorter than %.2f s (%.2f s)",
                     self.min_segment_duration_s, samples / 16000)
            return ""
        audio = np.frombuffer(pcm16_mono_16k, dtype=np.int16).astype(np.float32) / 32768.0

        def _run() -> str:
            segments, _info = self._decode(model, audio)
            kept: list[str] = []
            prev_text = ""
            for seg in segments:
                text = seg.text.strip()
                ok, reason = accept_segment(
                    text,
                    no_speech_prob=seg.no_speech_prob,
                    avg_logprob=seg.avg_logprob,
                    compression_ratio=seg.compression_ratio,
                    duration_s=float(seg.end) - float(seg.start),
                    prev_text=prev_text,
                    no_speech_threshold=self.no_speech_threshold,
                    log_prob_threshold=self.log_prob_threshold,
                    compression_ratio_threshold=self.compression_ratio_threshold,
                    min_duration_s=self.min_segment_duration_s,
                )
                if not ok:
                    self.rejected_segments += 1
                    log.info("stt dropped whisper segment (%.2f s): %s",
                             float(seg.end) - float(seg.start), reason)
                    continue
                kept.append(text)
                prev_text = text
            # all rejected -> "" : the pipeline treats that as no speech, not a fake turn
            return " ".join(kept).strip()

        return await asyncio.to_thread(_run)

    def _decode(self, model, audio) -> tuple:
        """transcribe() with the shipped decoding defaults, with an honest
        fallback if an installed faster-whisper version rejects one of them."""
        try:
            return model.transcribe(audio, **self._decode_opts())
        except TypeError as exc:
            log.warning("faster-whisper rejected the decoding options (%s); "
                        "retrying with library defaults — the transcript guard "
                        "still filters what comes back", exc)
            return model.transcribe(audio)

    async def test(self) -> HealthReport:
        try:
            await self._get_model()
            detail = (f"model {self.model_id} loaded (cpu/{self.compute_type}); "
                      f"guard in force: no_speech_prob <= {self.no_speech_threshold}, "
                      f"avg_logprob >= {self.log_prob_threshold}, "
                      f"compression_ratio <= {self.compression_ratio_threshold}, "
                      f"segment >= {self.min_segment_duration_s:.2f} s, "
                      f"condition_on_previous_text={self.condition_on_previous_text}")
            if self.rejected_segments:
                detail += (f"; transcript guard rejected {self.rejected_segments} "
                           "segment(s) since start")
            return HealthReport(ok=True, detail=detail)
        except Exception as exc:
            return HealthReport(ok=False, detail=str(exc))

    async def shutdown(self) -> None:
        self._model = None
