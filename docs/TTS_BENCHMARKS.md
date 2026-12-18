# TTS_BENCHMARKS.md — measured on this box, 2026-12-16

**Every number here is a measurement taken on this machine by `backend/tools/tts_bench.py`
(run at 2026-12-16 16:52 local, all three engines in one sitting; a second sitting at 16:40
is reported under "Two sittings" below). Vendor claims live in TTS_PROVIDER_COMPARISON.md and
are never mixed into these tables.** This replaces the 2026-12-11 tables, per this file's own
rule that a re-measurement replaces rather than decorates them. The replaced tables had one
wrong label worth naming: they printed `startup 12.4 s` for Goldfinch and `boot 4.5 s` for
Piper, and those figures were the **whole bench span**, not start-up — the harness timed the
engine becoming usable and the bench together. The instrument now separates `setup_s`
(probe + voice list) from `bench_s`, and the real story is that a local engine is usable in
**under 0.1 s** and pays its model load inside the first synthesis (`cold_ack`).

## How it is measured
- The harness drives the **product's own provider adapters** (`KokoroTTS`, `PiperTTS`,
  `GoldfinchTTS`), streaming into the same 16 kHz mono downlink path the app uses.
- **TTFA** = request start → first audio byte. **wall** = request start → last byte.
  **RTF** = wall / audio seconds (below 1.0 = faster than real time). **Median + p95 + min/max**
  over 5 reps; concurrency 1 and 4 (a 4-request batch: makespan + worst TTFA).
- **Cold** = the first call an engine makes (model load + kernel warm-up included; for Kokoro,
  the LAN server was already warm so its cold == warm minus noise).
- Corpus (fixed, from the harness): `"Got it."` · `"Sure, that makes sense."` ·
  `"Where exactly do you want to hold the next team meeting?"` · a two-sentence meeting reply ·
  a ~20 s monologue · one expressive line (`Ha, ha! Oh, I am sorry, I did not hear you there…`)
  measured per engine **without** provider tags (what the neutral pipeline sends) ·
  one `[laugh]/[sigh]/[breath]`-tagged line measured **only** on Goldfinch (other engines would
  read brackets aloud; the real pipeline never sends them unless the provider is native).

Reproduce: `cd backend && .venv/Scripts/python.exe tools/tts_bench.py --engines=goldfinch,kokoro,piper --reps=5 --concurrency=1,4 --base-url=http://YOUR-KOKORO-BOX:8880`
(full JSON: `tools/tts-bench-last.json`; summary printer: `tools/bench_summary.py`). Flags are parsed
by argparse, so `--help` or a typo prints usage instead of quietly starting a run against the default
server. An engine that cannot be measured is recorded in the JSON under `not_measured` with the
exception class, and the tool exits non-zero only if nothing at all could be measured — previously a
server that was not listening ended the whole run in a traceback, which is how a `--help` meant as a
dry run turned into a failed measurement.

## Hardware
Local box: Windows, AMD RX 7900 XTX GPU — but **Piper and Goldfinch ran CPU-only** (that is
their whole point; nothing local used CUDA). Kokoro ran against the maintainer's LAN
Kokoro-FastAPI server at `http://YOUR-KOKORO-BOX:8880` (its own GPU state is not observable from
here, so no claim is made about it). CPU threads: ONNX default = `max(1, min(4, cpu_count))`
for Goldfinch; Piper uses its installed default. Machine state during the 2026-12-16 runs: the
LocFinch orchestrator container was up, healthy and **idle** (no open call, no active provider use),
the backend test suite had finished a few minutes earlier, and nothing else of ours was running. It is
a shared desktop, so ordinary Windows background activity is inside the spread.

## Measured tables (median; p95 in parentheses) — sitting of 2026-12-16 16:52, reps 5

### Goldfinch (flockspeech, CPU-only ONNX, expressive) — usable in 0.09 s, probe 300 ms, cold ack 417 ms TTFA
| line | TTFA med (p95) | wall med | audio | RTF med | conc-4 worst TTFA |
|---|---|---|---|---|---|
| `Got it.` | **25.1 ms** (27.7) | 25.4 ms | 0.46 s | 0.055 | 37.1 ms |
| `Sure, that makes sense.` | 52.4 ms (55.4) | 52.5 ms | 1.40 s | 0.038 | 74.7 ms |
| question | 92.8 ms (98.2) | 93.0 ms | 3.04 s | 0.031 | 253.7 ms |
| ordinary reply | 26.4 ms (27.1) | 158.0 ms | 5.18 s | 0.031 | 47.3 ms |
| long monologue | 94.8 ms (103.5) | 598.7 ms | 19.75 s | 0.030 | 138.5 ms |
| expressive (word forms, no tags) | 38.4 ms (45.6) | 193.1 ms | 6.25 s | 0.031 | — |
| **gf_native ([laugh]/[sigh]/[breath])** | 88.1 ms (90.6) | 198.5 ms | 7.22 s | 0.028 | 188.8 ms |

### Piper (local CPU) — usable in 0.1 s, cold ack 333 ms TTFA (weights were already on disk)
| line | TTFA med (p95) | wall med | audio | RTF med | conc-4 worst TTFA |
|---|---|---|---|---|---|
| `Got it.` | **13.9 ms** (15.4) | 14.0 ms | 0.44 s | 0.031 | 26.0 ms |
| `Sure, that makes sense.` | 25.6 ms (27.1) | 25.9 ms | 1.50 s | 0.017 | 47.6 ms |
| question | 41.8 ms (44.4) | 42.1 ms | 2.79 s | 0.015 | 85.1 ms |
| ordinary reply | 16.9 ms (18.4) | 68.9 ms | 4.50 s | 0.015 | 31.8 ms |
| long monologue | 43.4 ms (46.9) | 243.7 ms | 18.55 s | 0.013 | 86.3 ms |
| expressive (word forms) | 21.9 ms (23.4) | 98.0 ms | 6.58 s | 0.015 | — |

### Kokoro (LAN server, whole-sentence requests) — probe 42.4 ms, 72 voices, cold ack 444 ms TTFA
| line | TTFA med (p95) | wall med | audio | RTF med | conc-4 worst TTFA |
|---|---|---|---|---|---|
| `Got it.` | 365.5 ms (385.2) | 365.8 ms | 0.91 s | 0.403 | 1 349.4 ms |
| `Sure, that makes sense.` | 416.1 ms (434.0) | 416.7 ms | 1.51 s | 0.277 | 1 470.5 ms |
| question | 409.6 ms (435.5) | 410.0 ms | 2.75 s | 0.149 | 1 613.8 ms |
| ordinary reply | 343.9 ms (354.4) | 571.2 ms | 5.61 s | 0.102 | 1 306.2 ms |
| long monologue | 387.1 ms (401.6) | 1 031.9 ms | 19.9 s | 0.052 | 1 291.4 ms |
| expressive (word forms) | 297.3 ms (316.0) | 628.4 ms | 5.88 s | 0.107 | — |

### Two sittings twelve minutes apart, because one run is not a measurement
The same command was run at 16:40 and 16:52 on the same day, nothing restarted between them.
The local engines agreed closely in absolute terms: Piper `Got it.` 15.9 → 13.9 ms, Goldfinch
question 102.6 → 92.8 ms, Piper long 50.0 → 43.4 ms. The percentages on the short lines look worse
than the reality because the numbers are tiny — the widest local swing was Goldfinch `Got it.`
43.9 → 25.1 ms, an 18 ms difference. **Kokoro-LAN moved more than any local engine: 306–382 ms in
the first sitting, 297–416 ms in the second.** Any claim about that server has to carry a ±60 ms
band; the local engines are stable to ±20 ms.

## What the numbers mean against the targets
- **First playable audio < 500 ms:** met by every engine warm, but the margin is not uniform.
  Worst warm median **416 ms** and worst p95 **436 ms**, both on the LAN Kokoro server — about
  64 ms of headroom, not the 130 ms the replaced December table implied. Local engines answer an
  acknowledgment in **14–52 ms**.
- **TTS faster than real time:** every RTF above is < 1.0. Piper runs **65–77×** faster than the
  audio it produces, Goldfinch **18–36×**; the LAN server is 2.5× on a short line (RTF 0.403) and
  19× on a long one, because its latency is a fixed per-request cost rather than a rate.
- **Concurrency 4** (four sentences in flight, e.g. pipeline burst): local worst TTFA 26–254 ms;
  the LAN server stretches to **1.29–1.61 s** — per-request servers serialize, local engines do not.
  If more than one voice ever needs to be produced at once, that is the row that decides the design.
- **Playback before the response completes:** the pipeline speaks the first sentence while the
  LLM still generates; with 14–95 ms sentence TTFA locally that gap is imperceptible, and ~0.4 s
  on the LAN server, which is still inside the generation time of a sentence.
- **Interruption:** not a table metric — proven in `backend/tests/test_expressive.py` (queued
  audio discarded, in-flight iterator `aclose()`d, playback cleared within one frame). With
  ADR-039 coalesced chunks the AUDIBLE stop is unchanged (one frame); what is bounded instead
  is wasted in-flight synthesis: at most one chunk of text (`LF_SPEECH_CHUNK_MAX_CHARS` chars,
  <0.5 s of Goldfinch CPU work at RTF 0.03). Goldfinch/Piper/Kokoro still cancel at their own
  sentence granularity — no sub-sentence stop is claimed (`backend/tests/test_speech_chunks.py`).

## Samples on disk (generated, not simulated — docs/samples/)
`gf_laugh.wav` (real `[laugh]` tag read as laughter), `gf_disfluent.wav` (um/uh fillers +
`[sigh]`/`[breath]`), `gf_pause.wav` (`[noise]`/`[throat]` disfluency tags), `junco_neutral.wav`
(neutral voice, same family) — generated 2026-12-11 by `tools/gf_samples.py`; `kokoro_*.wav`
and `piper_*.wav` from 2026-12-10.

## Honest caveats
- Goldfinch cold (417 ms) includes a lazy per-voice ONNX load; later sessions stay warm (the
  app keeps the provider instance alive per round 34's warm-pool discipline). `setup_s` says the
  adapter imports and answers a probe in 0.09 s, so the cost is in the first synthesis, not in
  start-up — which is the number the replaced table mislabelled as "startup 12.4 s".
- Goldfinch `gf_native` TTFA (88 ms in this sitting, 107 ms in the replaced one) is higher than
  plain text because the tagged line is longer and the disfluency tokens cost inference; it is
  still ~5× under the 500 ms budget.
- The LAN Kokoro server is measured through one unencrypted LAN hop. The second sitting puts
  ±60 ms of run-to-run noise on every Kokoro figure, which is why the target section quotes the
  worst p95 (436 ms) rather than the best median.
- The harness measures **timing and bytes, not listening quality.** Nothing in this file says a
  voice sounds right; that judgement belongs to a person hearing `docs/samples/`, and those files
  were not regenerated by this sitting (see above), so they are not evidence about this build.
- These are CPU-only numbers by construction. The GTX 1080 Ti qualification question is answered
  in TTS_PROVIDER_COMPARISON.md per candidate (Pascal: no BF16, no Flash-Attention).


## 2026-12-17 (round 56, ADR-091): what moving that load off the first reply buys

The "pays its model load inside the first synthesis" line above is now fixed behaviour rather than an
accepted cost: a WebRTC session calls the engine's ``warmup()`` while the browser is still connecting, so a
local voice weight is bound beside the ICE handshake instead of in front of the first answer. Measured in the
serving container against the image built from that commit, with ``backend/tools/tts_cold_cost.py``, run by hand
(one instrument, ``cold`` and ``warm`` modes in **separate processes**, because a cold load happens once per
process and cannot be timed twice in one run). The two runs per cell in the table were taken with that file's
body a few minutes before it was committed under this name -- same code, header aside, and the repro commands are
in its docstring. One sentence, 119 characters, rendered by these engines as
6.2-6.7 s of audio -- the probe prints the length rather than assuming it. Two runs per cell:

| engine | first audio chunk, cold | after ``warmup()`` | steady (second synthesis) | the load itself |
|---|---|---|---|---|
| Piper (``en_US-lessac-medium``, 63 MB onnx already on disk) | 311 / 462 ms | **84 / 132 ms** | 62-109 ms | 0.17-0.24 s (``warmup()`` 196-206 ms) |
| Goldfinch (``goldfinch`` voice, weights in the wheel) | 308 / 425 ms | **161 / 164 ms** | 134-151 ms | 0.11-0.12 s (``warmup()`` 114-123 ms) |

A first pair of runs, made by copying the changed adapter files into the running container **before** its image
was rebuilt, put Piper at 334-378 ms cold and 96-167 ms warmed, and Goldfinch at 492-535 ms and 185-282 ms. Four
runs per cell in total, which is why these are ranges: the spread is the measurement, not noise to be averaged
away.

Two honest limits. Goldfinch still arrives later after a warm-up than steady state does: its voice weight was the
whole 0.11-0.12 s, so the remaining 10-30 ms margin is the phonemizer initialising its backend once (it logs one
line, before the first chunk of the first synthesis, and never again) plus the first render -- that split has not
been timed separately, so it is not booked as recoverable. And these are engine-process measurements of **produced**
audio, not heard audio: the voice selected on this box is a Kokoro LAN server, whose ``warmup()`` does nothing
because it has nothing local to load, so no live-call first-audio number changed on this machine and none is
claimed. The session wiring is covered by tests, not by a call, and nobody listened to any of it.
