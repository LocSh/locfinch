# STT engine evaluation (2026-12-10) — decision data for the maintainer

> **Update (2026-12-13, round 48, ADR-058):** the maintainer's call is recorded — the product now **ships**
> `LF_STT_ENGINE=faster_whisper` with `base.en` on CPU, which is exactly the recommendation this page makes
> (line 59 below). The measurements keep their dated 2026-12-10 context; the sentences that say the default is
> "unset" were true until round 48 closed that gate.

Purpose: measure candidate engines **on this machine** with **real audio** so the
ADR-006 default-engine choice is made on data, not vibes. Nothing here is
integrated — the eval ran in a throwaway venv (`%TEMP%\vf-stt-eval`), the
product venv and requirements.txt are untouched.

Audio: `backend/tests/data/speech_16k.wav` (16 kHz mono, 169 s; first 60 s used),
news/rally speech — noisy, accented, fast. Hardware: Ryzen 7 9800X3D (CPU
inference for all runs; the RX 7900 XTX has no practical Windows CTranslate2
path, so CPU numbers are the honest deployment numbers).

## Candidates measured

### Vosk (`vosk` 0.3.x, model `vosk-model-small-en-us-0.15`, 70 MB extracted, Apache-2.0)
- Model load: **0.3 s**. Real-time factor: **RTF 0.060** (≈16× faster than real time).
- **True streaming**: continuous partial hypotheses (544 partial updates in 60 s)
  plus endpoint-finalised results (4 finals in 60 s). Endpointing built in.
- Sample output (verbatim): `donald trump and sarah palin with an encore performance today …`,
  `… and yet the g o b m` — lowercase, no punctuation, occasional spelling of acronyms.
- Independent WER figures put the small Vosk model around **~10% on clean read
  speech** ([whipscribe comparison](https://whipscribe.com/blog/vosk-vs-whipscribe-2026));
  larger Vosk models (~450 MB–1.8 GB) trade size/disk for accuracy.

### faster-whisper (`base.en`, int8, CPU; MIT)
- Model download+load: 3.3 s (145 MB cached under `~/.cache/huggingface`).
- Batch RTF on a 60 s clip: **0.031** (1.83 s wall). **This is batch, not streaming.**
- Segment-style use (what our VAD pipeline would do — transcribe each VAD segment):
  5 s segments → **~0.30 s wall each**, consistently (0.29–0.32 s over 6 segments).
  That 0.30 s was a host-side bench estimate. The same span measured **inside the
  running app** in round 56 is 0.17–0.31 s per segment, and it barely grows with the
  length of the segment — see "Measured in the running app" below. End-to-end, a
  person waits the VAD end-of-speech tail (500 ms at the shipped default; 200 ms on a
  Quick Start profile) **plus** that decode time.
- Quality is clearly higher: correct casing and punctuation
  (`Donald Trump and Sarah Palin with an encore performance today.`).
  Whisper-class accuracy figures ~2.7–4% WER on clean speech
  ([same comparison](https://whipscribe.com/blog/vosk-vs-whipscribe-2026)).
- **Verified live inside LocFinch** (round 17, 2026-12-10): with `LF_STT_ENGINE=faster_whisper`,
  VAD segments were transcribed end-to-end over WebRTC in both the aiortc loopback and a real browser
  (fixture speech → exact sentence, three segments, `speech_stopped`→transcript 0–1 s by event timestamps;
  first-run model download+load happened inside the running server). See CHANGELOG.md (round 17).

### ufal/whisper_streaming (the earlier ADR-006 candidate name)
Not run (heavy deps), but its own paper/repo documents the mechanism: Whisper +
"local agreement policy with self-adaptive latency" — i.e. **buffered re-decoding
that approximates streaming** ([paper](https://arxiv.org/html/2307.14743),
[repo](https://github.com/ufal/whisper_streaming)). Typical added latency is
multi-second, and it is still not a native streaming model — exactly the
"batch Whisper presented as streaming" trap this project forbids.

## Measured in the running app (round 56, 2026-12-16)

Numbers above are host-side benches of the library. These are the same span measured
**inside LocFinch**, end to end, over WebRTC: the moment the server publishes
`user.speech_stopped` for a segment to the moment `user.transcript.final` for that
segment arrives. Probe: `backend/tools/turn_latency.py [base] [turns] [clip_seconds]`
(the test fixture spoken through a peer connection, hands-free turn, `faster_whisper
base.en` selected; needs the admin token in `LF_TOKEN`). Runs at 4 s and 10 s clip
lengths, 6 turns each, against the running container.

Two numbers, because they are two different things.

**(a) what the decoder itself costs, logged per call.** Every `transcribe()` call now
writes one line — `stt decoded N s of audio in M ms` — so the answer to "why was that
transcript slow?" is on the record instead of inferred. 27 such lines from the runs:

| audio in the segment | decoder wall time |
|---|---|
| 0.35–0.54 s (nothing survived the guard) | 2–207 ms |
| 1.91–2.15 s | 168–229 ms |
| 2.88–2.91 s | 195–226 ms |
| 4.50–4.51 s | 217–231 ms |
| 7.29–7.31 s (two whisper segments out of one segment) | 226–276 ms |
| **the first segment a session decodes** | **1,052–3,477 ms** *(see 'Correction and resolution' below: most of that was the model load, and ADR-090 moved it to session setup)* |

The decode does not scale with how long you talked: 7.3 s of audio cost 0.23 s, 2.1 s
of audio cost 0.17–0.23 s. On this CPU (int8) faster-whisper runs 10–30× faster than
realtime, which agrees with the 0.031 batch RTF measured in the library bench above.

**(b) end of speech to transcript, paired per turn.** With 10 s clips: **219, 222, 219,
226, 225, 222 ms** — six turns, spread of 7 ms. With 4 s clips: 3,478 (first turn of
the run), 313, 202, 173, 195, 229 ms.

A correction, stated plainly, because numbers from this round were wrong before they
were right. Earlier runs of the same probe reported 3.7 s and 8.5 s for some turns, and
a docstring was written around those figures before the instrument was fixed. They were
the **probe's** latency, not the product's: the tool paired a `user.speech_stopped`
belonging to the previous turn, or belonging to a short speech burst that the transcript
guard then discarded (the decoder logs `0 whisper segment(s)` for those), with the next
real transcript. `turn_latency.py` now ignores events that arrived before the turn began
feeding, pairs the last stop before that turn's first transcript, and prints
`stops_seen` / `finals_seen` so an empty tail is visible rather than silently folded into
a latency number. The decoder line above independently rules the old figures out: no call
took more than 3.5 s, and only the first call of a session took more than 0.31 s (the reason turned out to be the model load, below).

A 10 s utterance is usually **not** one segment: the VAD cut it into two intervals
(three in one turn), and each produced its own transcript. Per-utterance transcripts
are not what segment STT does, and the count is now printed for that reason.

- **Steady state: 0.17–0.31 s per segment** — better than the 0.30 s bench estimate,
  and the transcript text was identical every turn ("Donald Trump and Sarah Palin." at
  4 s, the same longer sentence at 10 s), so this is the same work, not less of it.
- **The first segment a session decodes costs 1.0–3.5 s** instead of ~0.2 s: 1,237 ms
  and 1,052 ms as the first turn of two runs, 261 ms as the first turn of a third run
  (same container, minutes after the first), 3,477 ms as the first turn of a fourth.
  The cause is **not established** — a first-call CTranslate2 warm-up and an
  idle-evicted model both fit the pattern; "longer utterances take longer" does not,
  because the later segments of that same run were 0.22 s and a 7.3 s segment decoded
  in 0.23 s. Without the cause, what can be said is only what was seen: the first
  transcript of a call can cost one to three seconds. Cheap to test, not built this
  round: one warm-up transcribe of a silence buffer at startup, then measure the first
  segment again.
  *(Answered in 2026-12-17: it was the model load, 0.33–0.70 s, paid inside that first call -- but a silence warm-up was the wrong test and warms nothing. See 'Correction and resolution' below.)*
- The span measured from the server's own event timestamps equals the span measured
  from client-side arrival times to the millisecond, so it is not a clock-skew artefact.
- **Not included in that number:** the VAD end-of-speech tail before the segment is
  handed to STT (500 ms at the shipped default; 200 ms on this box's Quick Start
  profile), and everything after the transcript — first LLM token, synthesis, first
  audible frame. Those spans are **still unmeasured**: on this box the selected
  language model's server (Ollama on the host) was not running during the probe, so
  there was no answer to time. Stated as an open measurement rather than guessed at.
- One behaviour this did expose, and it is the product's rather than the probe's: the
  VAD publishes `user.speech_stopped` for a short burst that the transcript guard then
  discards, so a stop event does not always lead to a transcript — `stops_seen` was
  larger than `finals_seen` in 5 of the 12 turns. A client that waits for a transcript
  after every stop will look like it is hanging at those pauses.
- Whether to build streaming STT is decided with these numbers in **ADR-080**;
  **ADR-082** records this corrected measurement, the per-call decoder line, and what
  it does and does not change.

## Correction and resolution, 2026-12-17 (round 56, ADR-090)

The open question in the bullets above -- "the first segment a session decodes
costs 1.0-3.5 s, cause not established, cheap to test, not built" -- is now
answered for the part that could be measured. The rest is named as still
unexplained rather than tidied away.

Measured in the **serving container** on this box (base.en / int8, CPU, 16
vCPUs, weights already in `HF_HOME` on the data volume), two fresh processes:

| span | run 1 | run 2 |
|---|---|---|
| building the `WhisperModel` object | 590 ms | 326 ms |
| first decode after that build | 279 ms | 191 ms |
| steady decodes, 2.00 s of audio | 149-161 ms | 149-165 ms |
| decode, 4.00 s of audio | 202 ms | -- |
| decode, 8.00 s of audio | 232-280 ms | -- |

Through the app's own adapter rather than the library directly, the build
measured 703 ms, 435 ms and 351 ms, and the first-decode penalty after a build
was 28-105 ms. Two runs each, so read these as the size of the parts, not as
promised figures.

* **The load is the expensive part, and it was being paid at the worst moment.**
  0.33-0.70 s to build the model, inside the first `transcribe()` call -- the
  first sentence the person said. The per-call log line added in ADR-082 times
  the decode only, so the load never appeared in any log, which is why this took
  three rounds to find.
* **A warm-up made of silence warms nothing: 2-22 ms.** With `vad_filter=True`
  faster-whisper runs its voice-activity filter first and returns at once when
  it hears no speech, so the decoder is never reached. Forcing a decode instead
  (filter off, 1.00 s of zeros) costs about 190 ms and removes about 30-100 ms.
  Not worth doing, and now documented so nobody builds it.
* **What was built:** the model load moved to session setup
  (`FasterWhisperSTT.warmup()`, started next to the session's STT worker, off
  the event loop, never allowed to fail the call). Verified live on the rebuilt
  container rather than asserted from the code: `stt warm-up: base.en (int8,
  cpu) ready in 0.70 s` at 17:37:51, before any audio had been decoded, and that
  session's first segment then decoded in 260 ms for 2.15 s of audio (181 ms and
  215 ms for the next two turns). One warm-up line across two sessions: the
  model loads once per process. A 0.54 s segment decoded in 2 ms with zero
  whisper segments -- the VAD skipping the decoder again.
* **What is still unexplained (KI-11):** the 3,477 ms first decode in the fourth
  run above. A 0.7 s load explains a good part of a 1.0-3.5 s *wait*, not 3.5 s
  of *decode*. That run came from a different container on a different day; on
  this box no decode has exceeded 280 ms. The number stays in the record.
* The spans after the transcript (first token, synthesis, first audible frame)
  are **still unmeasured**, as they were: the language model selected on this
  box (Ollama on the host) was not running during this probe either, and the
  turn ended in `provider_error` with `Ollama request failed: ConnectError`.

## Honest summary for the choice

| | Vosk small | VAD-segmented faster-whisper | whisper_streaming-style |
|---|---|---|---|
| Native streaming partials | yes | no (segment finals only) | approximated |
| Transcript latency after you stop talking | ~0.2–0.6 s (endpointer) | decode **measured 0.17–0.31 s** in the app, and it barely grows with segment length (7.3 s of audio: 0.23 s). The first segment of a session used to carry a 0.33–0.70 s model load as well; ADR-090 moved that load to session setup, and the correction below has the parts. Plus the VAD tail: 500 ms shipped default, 200 ms on a Quick Start profile | typically ≥2 s (their reported figures, not measured here) |
| CPU cost | trivial (RTF 0.06) | light (RTF 0.03 batch) | heavier (re-decodes) |
| Quality (this audio) | readable, raw | good, punctuated | good |
| Model size | 70 MB (small) | 145 MB (base.en) | Whisper weights |

**Recommendation after measurement** (ADR-006 still the maintainer's call): use
**faster-whisper on VAD segments** as the default — it matches our turn-based
barge-in design (a transcript is needed exactly when speech ends), its
final-transcript latency is inside conversation tolerance (measured in the app:
0.17–0.31 s of decode after the VAD tail, above), and quality is far
above the small Vosk model. Optionally add Vosk behind an adapter later for
live partial captions if wanted. This replaces the earlier "whisper-streaming"
name in ADR-006 notes, whose mechanism we now know is buffered re-decoding, and
we will not label batch transcription as streaming anywhere in the UI:
transcripts arrive as segment finals, and the UI will say exactly that.

## Tuning notes (2026-12-11 — after the maintainer's hallucination report)

The live-verified run above used library decoding defaults, and the maintainer then
reported transcripts inventing speech on noise-only segments (the "Okay. … Bye.
Bye. Bye…" loop). Root cause, in the decoder's own terms: a VAD-gated segment of
background noise still gets a plausible-looking best hypothesis (Whisper's
language prior), and with `condition_on_previous_text=True` that invented text
enters the prompt for the next windows — one hallucination cascades into a loop.

The shipped adapter (ADR-038) now runs with: `condition_on_previous_text=False`,
`log_prob_threshold=-0.6` (library default −1.0 — we ship stricter),
`no_speech_threshold=0.6`, `compression_ratio_threshold=2.4`, `vad_filter=True`,
`beam_size=2`, `temperature=(0.0, 0.2)`, and skips audio under 0.30 s. On top of
the decoder, a pure transcript guard drops segments by the decoder's own
signals — `no_speech_prob`, `avg_logprob`, `compression_ratio` (the loops
compress pathologically well, which is what kills the "Bye bye bye" pattern) —
plus repeated-previous-segment and ≤3-word-cycle repeats. All drops log at INFO
and count on the instance.

Trade-off stated honestly: these thresholds can eat quiet real speech — a very
low-confidence real sentence is dropped, and the user re-says it. That errs
toward silence, never toward invented turns, which is the direction the maintainer
asked for. These five dials — `vad_filter`, `no_speech_threshold`,
`log_prob_threshold`, `beam_size`, `min_segment_duration_s` — are now
per-configuration fields on a speech-to-text provider card (ADR-041): a user
dials them in the app, the provider instance the app builds really receives
them, and a blank field keeps the shipped default above, so the guard cannot
be turned off by accident. They are still not environment settings.
`condition_on_previous_text`, `compression_ratio_threshold` and `temperature`
stay code-only. Measure on the maintainer's real segments before changing any of it;
no threshold change here has been live-measured yet.

## Repro
Scripts live in `%TEMP%\vf-stt-eval\` (`eval_vosk.py`, `eval_fw.py`), venv same
dir. Eval artifacts intentionally not committed.
