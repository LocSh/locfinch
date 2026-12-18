"""Speak pipeline (Phase 4): assistant text deltas -> sentences -> TTS -> downlink buffer.

Bus-driven and decoupled: it subscribes to the session's event stream, so it
needs no changes inside the orchestrator. Discipline mirrors the rest of the
codebase:
- sentences are tagged with the generation they belong to; results are only
  pushed to the audio buffer while that generation is still current;
- an assistant.interrupted event flushes the output buffer immediately
  (barge-in must stop audio within one frame, not after a whole sentence);
- the synthesize iterator is aclose()d when a generation goes stale.

Chunking (ADR-039): one micro-sentence per synthesis call sounded robotic — prosody
resets per call, so short clauses came out staccato. Now the FIRST chunk of a reply
is still the first sentence alone (first-audio latency), and afterwards consecutive
sentences ALREADY waiting in the queue coalesce into one synthesis call (joined with
a single space, budgeted by LF_SPEECH_CHUNK_MAX_CHARS, folded while short per
LF_SPEECH_CHUNK_MIN_CHARS). The coalescer never waits: if the queue is empty the
chunk is what it is. No artificial silence is inserted between plain merged
sentences — their punctuation (and the provider's own inter-sentence pacing, e.g.
Goldfinch's `pause` knob) carries the beat; explicit {p:...} beats stay real silence.
Interruption honesty: the audible stop is unchanged (buffer cleared within one
frame); what grows with coarser chunks is wasted *computation* — at most one
coalesced call's work is thrown away, and adapters that yield internally per
sentence (Goldfinch/Piper/Kokoro) still cancel at that internal sentence
granularity. No provider is claimed to stop below its own granularity.
"""
from __future__ import annotations

import asyncio
import re
from collections import deque

from ..config import get_settings
from ..events.schemas import Event, EventType, make_event
from ..providers.failures import human_cause
from . import failurelog
from . audio_out import PcmOutBuffer
from . expressive import render, pcm_scale

SENTENCE_END = re.compile(r"(.+?[.!?\n]|\S{120,}\b)", re.DOTALL)
INTERNAL_RATE = 16_000  # downlink mono PCM16 kHz, same as audio_out


class SpeakPipeline:
    def __init__(self, session_id: str, bus, sessions, tts, outbuf: PcmOutBuffer, *,
                 chunk_max_chars: int | None = None,
                 chunk_min_chars: int | None = None) -> None:
        self.session_id = session_id
        self._bus = bus
        self._sessions = sessions
        self._tts = tts
        self._outbuf = outbuf
        self._sub = bus.subscribe(session_id)
        self._task: asyncio.Task | None = None
        self._worker_task: asyncio.Task | None = None
        # deque (not asyncio.Queue): the coalescer must PEEK the pending queue
        # without consuming it; _q_ready replaces the queue's blocking get().
        self._sent_q: deque[tuple[str, int]] = deque()
        self._q_ready = asyncio.Event()
        cs = get_settings()
        self._chunk_max = max(0, chunk_max_chars if chunk_max_chars is not None
                              else cs.speech_chunk_max_chars)
        self._chunk_min = max(0, min(chunk_min_chars if chunk_min_chars is not None
                                     else cs.speech_chunk_min_chars, self._chunk_max))
        self._first_chunk = True  # first chunk of a reply stays one sentence
        self._pending = ""
        self._active_gen: int | None = None
        self.sentences_spoken = 0
        # A voice that has died says nothing, which looks exactly like a call with
        # nothing left to say. One event per call explains it; see _worker.
        self._tts_reported = False
        # The mirror of that: the first audio of a generation announced once, so a
        # voice that starts producing again can retract its own complaint on the
        # call page instead of leaving a stale claim up. One per generation.
        self._speech_announced: int | None = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())
        self._worker_task = asyncio.get_running_loop().create_task(self._worker())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        if getattr(self, "_worker_task", None):
            self._worker_task.cancel()
        self._bus.unsubscribe(self.session_id, self._sub)

    def _enqueue(self, sentence: str, gen: int) -> None:
        self._sent_q.append((sentence, gen))
        self._q_ready.set()  # the worker's blocking wait wakes; never blocks here

    def _flush_sentences(self, gen: int) -> None:
        while True:
            m = SENTENCE_END.match(self._pending)
            if not m:
                break
            sentence = m.group(1).strip()
            self._pending = self._pending[m.end():]
            if sentence:
                self._enqueue(sentence, gen)

    async def _run(self) -> None:
        while True:
            ev: Event = await self._sub.get()
            t = ev.type
            if t == EventType.ASSISTANT_RESPONSE_STARTED:
                self._active_gen = ev.generation_id
                self._pending = ""
                self._first_chunk = True  # new reply: first chunk small again (TTFA)
            elif t == EventType.ASSISTANT_TEXT_DELTA and ev.generation_id == self._active_gen:
                # speech deltas carry marker-normalized text in "speech"
                # (ADR-036); "text" is the display copy (placeholders removed)
                self._pending += ev.payload.get("speech") or ev.payload.get("text", "")
                self._flush_sentences(self._active_gen)
            elif t == EventType.ASSISTANT_RESPONSE_COMPLETED and ev.generation_id == self._active_gen:
                # flush the tail unconditionally: replies without terminal
                # punctuation must still be spoken (regex nudge never matched)
                tail = self._pending.strip()
                self._pending = ""
                if tail:
                    self._enqueue(tail, self._active_gen)
                self._active_gen = None
            elif t == EventType.ASSISTANT_INTERRUPTED:
                # immediate stop: drop pending audio AND unspoken sentences
                self._outbuf.clear()
                self._pending = ""
                self._active_gen = None
                self._sent_q.clear()

    async def _make_room(self, sess, gen: int) -> bool:
        """Wait until the downlink can take more audio. False = interrupted while waiting.

        A CPU voice like Goldfinch renders about 33x faster than real time, so a
        long reply lands far ahead of the track's pacing. Writing it anyway
        pushed the queue past its ceiling and threw away the OLDEST UNPLAYED
        audio — the listener heard the reply begin, then jump into the middle of
        a sentence (ADR-066). Waiting here loses nothing: the rest of the reply
        is synthesized once the listener has caught up.

        The generation is re-checked on every pass, including the pass where room
        appeared: a barge-in empties the queue, and a producer that only looked at
        the queue would happily start filling it again with audio from a reply the
        listener had already stopped.
        """
        while True:
            if not sess.is_current(gen):
                return False
            if self._outbuf.has_room():
                return True
            await self._outbuf.wait_room()  # bounded: wakes on take, on clear, or on the beat

    def _announce_speech(self, gen: int) -> None:
        """Tell the session that audio for this generation now exists (ADR-086).

        This is the event the client has been waiting for to be allowed to clear a
        ``stage: "tts"`` complaint: until now v1 reserved ``assistant.speech.started``
        but never sent it, so a voice that recovered left its own error on screen.
        The statement is deliberately narrow -- audio was synthesized and handed to
        the downlink buffer. Nothing here claims a person heard it: delivery from the
        server to a speaker is WebRTC's business, and a headless test cannot hear it
        either. Emitted once per generation, at the first real chunk (a timing beat
        is silence, not speech).
        """
        if self._speech_announced == gen:
            return
        self._speech_announced = gen
        self._bus.publish(make_event(
            EventType.ASSISTANT_SPEECH_STARTED, self.session_id,
            generation_id=gen,
            payload={"engine": getattr(self._tts, "name", "unknown")},
        ))

    async def _worker(self) -> None:
        while True:
            while not self._sent_q:
                self._q_ready.clear()
                await self._q_ready.wait()
            sentence, gen = self._sent_q.popleft()
            chunk = [sentence]
            size = len(sentence)
            if not self._first_chunk:
                # coalesce ONLY text already waiting; never wait for more text.
                # Fold while the chunk is short (below MIN) or the next queued
                # sentence is short — that is what stops short clauses from
                # getting their own staccato call. MAX always wins; two full
                # sentences keep their natural boundary.
                while self._sent_q:
                    nxt, nxt_gen = self._sent_q[0]
                    if nxt_gen != gen or size + 1 + len(nxt) > self._chunk_max:
                        break
                    if size >= self._chunk_min and len(nxt) >= self._chunk_min:
                        break
                    self._sent_q.popleft()
                    chunk.append(nxt)
                    size += 1 + len(nxt)
            self._first_chunk = False
            sess = self._sessions.get(self.session_id)
            if sess is None or not sess.speak or not sess.is_current(gen):
                continue
            text = " ".join(chunk)  # one space only; punctuation carries the beat
            # The session's own voice, read per segment: a change made mid
            # conversation lands on the next sentence, never on audio already
            # playing. Empty = whatever the engine was built with.
            voice = sess.tts_voice or None
            try:
                segments = render(text, self._tts)
                spoke = False
                for seg_text, seg_settings, pause_ms in segments:
                    if not sess.is_current(gen):
                        break
                    if seg_text:
                        agen = self._tts.synthesize(seg_text, voice=voice,
                                                    settings=seg_settings)
                        stale = False
                        async for ach in agen:
                            if not sess.is_current(gen):
                                await agen.aclose()
                                stale = True
                                break
                            data = ach.pcm16
                            vol = seg_settings.get("volume")
                            if vol is not None:
                                data = pcm_scale(data, vol)
                            if not await self._make_room(sess, gen):
                                # interrupted while waiting for the listener to catch up
                                await agen.aclose()
                                stale = True
                                break
                            self._outbuf.put(data)
                            # Narrow claim, and it is the useful one: this reply now
                            # has audio on its way (ADR-086). Called after the put, so
                            # a client that clears a voice complaint on this event is
                            # not being told the pipeline works when it merely started.
                            self._announce_speech(gen)
                        if stale:
                            break
                        spoke = True
                    if pause_ms:
                        # real silence at a timing beat: honest pacing, no fake audio
                        self._outbuf.put(b"\x00" * (pause_ms * INTERNAL_RATE * 2 // 1000))
                if spoke:
                    # counts SENTENCES folded into the call, not calls: coarser
                    # chunks must not silently change what the tests count
                    self.sentences_spoken += len(chunk)
            except Exception as exc:  # noqa: BLE001 - a dead voice still says one thing
                import logging

                logging.getLogger("locfinch.speak").warning(
                    "tts failed for session %s", self.session_id, exc_info=True)
                if not self._tts_reported:
                    # A voice engine that cannot synthesize leaves the call looking
                    # calm and finished: the text arrives, no sound does, and it reads
                    # as a broken speaker at the far end. Say so once on the session;
                    # each further failure stays in the log. The clause below comes
                    # from app/providers/failures.py, which builds it from the
                    # exception CLASS only: provider text can carry a URL or a key,
                    # and this payload travels to the browser (ADR-083).
                    self._tts_reported = True
                    msg = (f"speech synthesis failed: "
                           f"{human_cause(exc, 'the voice engine')}; the detail is in the log")
                    self._bus.publish(make_event(
                        EventType.PROVIDER_ERROR, self.session_id,
                        generation_id=self._active_gen or 0,
                        payload={"message": msg, "stage": "tts"},
                    ))
                    # Same sentence in the server's short memory, so the Diagnostics
                    # page can answer this after the call has been hung up (ADR-085).
                    failurelog.record(kind="provider.error", stage="tts",
                                      session_id=self.session_id, message=msg)
