"""faster-whisper segment adapter (BATCH transcription, honestly labeled).

Not streaming: a transcript appears only after the whole VAD segment is decoded.
Measured in the serving container (docs/STT_EVALUATION.md) that the
decode costs 0.15-0.28 s and barely depends on how long the segment was -- 2.13 s
of audio in 0.15-0.28 s, 8 s of audio in 0.23-0.28 s. What used to look like a
slow first segment was mostly something else: loading the model, 0.33-0.70 s,
which this adapter paid inside the first transcribe() until ADR-090 moved it to
session setup (see warmup()). Each call logs its own audio length and decode
time, so "why was that transcript slow?" has an answer on the record. Requires
the optional package:
    pip install faster-whisper
and downloads its model weights on first use (from Hugging Face, into HF_HOME --
the compose file points that at the data volume so they are not re-downloaded).
Engine choice is the maintainer's; faster_whisper is the shipped default (ADR-058) and
an empty LF_STT_ENGINE turns speech recognition off.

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
import time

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
                 min_segment_duration_s: float = MIN_SEGMENT_DURATION_S,
                 cpu_threads: int | None = None) -> None:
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
        # Thread budget for the CTranslate2 decode. None keeps the library's
        # own default (measured on this box's 16-vCPU container: 0.15-0.28 s
        # for a 2 s segment when the host is idle, 2.8-8.5 s when the host is
        # saturated -- see docs/VOICE_AUDIT_2026-12.md sec 3 on KI-11). The
        # cap cannot undo host oversubscription, but it keeps one decode from
        # trying to command every core while the rest of the box is busy.
        self.cpu_threads = cpu_threads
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
                    load_kwargs: dict = {"device": "cpu",
                                         "compute_type": self.compute_type}
                    if self.cpu_threads:
                        load_kwargs["cpu_threads"] = self.cpu_threads
                    self._model = await asyncio.to_thread(
                        WhisperModel, self.model_id, **load_kwargs,
                    )
                    log.info("faster-whisper model %s loaded (%s, cpu%s)",
                             self.model_id, self.compute_type,
                             f", {self.cpu_threads} threads" if self.cpu_threads else "")
        return self._model

    async def warmup(self) -> bool:
        """Load the model while the call is still being set up.

        Measured in the serving container (base.en/int8 on CPU, the
        weights already in the HF cache on the data volume): building the
        WhisperModel object costs 0.33-0.70 s across two cold processes, and
        the adapter paid it *inside* the first transcribe() -- the first thing
        the person said. Warming only the decoder was measured too: the
        first-decode penalty after a build is about 30-100 ms, and a warm-up
        built out of silence is worth nothing at all (2-22 ms, because
        vad_filter runs first and returns at once when it hears no speech, so
        the decoder never runs). So the load is the only part worth moving.

        Returning False is not fatal: the first transcribe() will try again and
        report the real failure where a person can see it.
        """
        if self._model is not None:
            return True
        t0 = time.perf_counter()
        try:
            await self._get_model()
        except Exception as exc:  # a warm-up must never be the reason a call fails
            log.warning("stt warm-up could not load %s (%s); the first segment "
                        "will try again", self.model_id, exc)
            return False
        log.info("stt warm-up: %s (%s, cpu) ready in %.2f s",
                 self.model_id, self.compute_type, time.perf_counter() - t0)
        return True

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
            # Why this line exists: a mid-round guess about "why did that
            # transcript take three seconds" once went into a docstring and
            # turned out to be wrong, and no log had the number. So record the
            # wall time against the audio length on every call. No transcript
            # text: log lines are readable by anyone holding the admin token,
            # and this is speech the person said, not metadata.
            #
            # What the numbers say now (serving container, base.en /
            # int8, 16 vCPUs, three runs each): 0.15-0.16 s for 2 s of audio,
            # 0.20 s for 4 s, 0.23-0.28 s for 8 s, so roughly 30-80 ms per
            # audio-second. The earlier published claim this replaces -- "0.17
            # to 0.31 s steady, 1.0 to 3.5 s for the first segment a session
            # decodes" -- is NOT reproduced here, and the reason matters: this
            # span times the DECODE only. The model load that used to delay the
            # first sentence (0.33-0.70 s, moved to session setup in ADR-090)
            # happens above it in transcribe(), where no log line covered it.
            # The upper end of that old range came from a different machine and
            # is still unexplained; it is recorded as such in the maintainer's known-issues list.
            t0 = time.perf_counter()
            segments, _info = self._decode(model, audio)
            kept: list[str] = []
            dropped = 0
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
                    dropped += 1
                    log.info("stt dropped whisper segment (%.2f s): %s",
                             float(seg.end) - float(seg.start), reason)
                    continue
                kept.append(text)
                prev_text = text
            # Timed AFTER the loop, not after _decode(): model.transcribe() hands
            # back a lazy generator, so the decoding happens while the loop above
            # pulls segments from it. (The first version of this line timed the
            # call only and reported 4 ms for 4.5 s of audio, which was false.)
            decode_ms = round((time.perf_counter() - t0) * 1000)
            log.info("stt decoded %.2f s of audio in %d ms (cpu/%s, %d whisper "
                     "segment(s), guard kept %d, dropped %d)",
                     samples / 16000, decode_ms, self.compute_type,
                     len(kept) + dropped, len(kept), dropped)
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
