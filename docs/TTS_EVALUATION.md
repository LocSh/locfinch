# TTS engine evaluation (2026-12-10) — decision data for the maintainer

> **Update (2026-12-13, round 48, ADR-058):** the maintainer's call is recorded — the product now **ships**
> `LF_TTS_ENGINE=goldfinch` (Goldfinch/flockspeech as the expressive default, **Piper** as the neutral
> fallback, Kokoro where its box exists). Everything below keeps its dated 2026-12-10 measurement context:
> it compared Piper against Kokoro, and round 38's `docs/TTS_BENCHMARKS.md` +
> `docs/TTS_PROVIDER_COMPARISON.md` superseded it with all three engines. The sentences here that say the
> product default is "unset" or "still the maintainer's call" were true until round 48 closed that gate.

Purpose: measure the two candidate text-to-speech engines **on this machine** so
the ADR-007 default-voice choice rests on data, not vibes. Nothing here is
integrated: the eval ran in a throwaway venv (`%TEMP%\vf-tts-eval`); the product
venv and `requirements.txt` are untouched. Until the maintainer picks, the product
ships only the `mock` engine, which is labelled "tones, not speech" everywhere.

Hardware: Ryzen 7 9800X3D, **CPU inference** (onnxruntime 1.32.0 on Python 3.14
— both engines installed cleanly from PyPI, no source builds).
Test texts: a 61-char greeting and a 191-char multi-sentence Home-Assistant-style
reply. Sample outputs are committed under `docs/samples/` so the maintainer can
compare the actual voices by ear.

*This file records the 2026-12-10 eval run; later sections record what was integrated since, up to the
**round 56** re-measurement at the bottom. Two cautions when reading the eval section: every Kokoro figure
in it belongs to the **local `kokoro-onnx` library** path, which the product does not use — the product's
Kokoro is a Kokoro-FastAPI server, re-measured on 2026-12-16 in `TTS_BENCHMARKS.md`. And the lines below
that say "the product default is still unset" describe rounds 20 and 35, not today: the shipped default is
Goldfinch (ADR-058; `app/config.py` has `tts_engine: str = "goldfinch"`).*

## Candidates measured

### Piper (`piper-tts` 1.9.0, voice `en_US-lessac-medium`, 63 MB ONNX, MIT; voice CC-BY)
- Download 63 MB in ~2 s; **import 0.26 s, model load 0.47 s**. Output 22 050 Hz mono.
- First synthesis (cold, includes ONNX kernel warm-up): greeting 61 chars → **0.99 s** wall for 3.56 s audio.
- Warm: greeting **0.073–0.085 s** (RTF ≈ 0.022, ≈45× real time);
  191-char reply: **0.19 s** for 10.1 s audio (RTF 0.018).
- **Streams**: `synthesize()` yields audio chunks — **first audio chunk after 0.054 s**
  for the 191-char reply. That is the number that matters for speak-as-you-generate.
- Single dependency, stable API (one rename warning: `import piper` → `import piper_tts` in 2.0).
- Voice: clear, synthetic-neutral; many voices available at ~25–110 MB each.

### Kokoro-82M (`kokoro-onnx` 0.4.7 + fp32 ONNX export 325 MB + voices 28 MB, Apache-2.0)
**Retired path.** These are eval figures for running Kokoro as a local library on CPU. The product never
shipped that integration: `app/providers/tts/kokoro.py` talks to a Kokoro-FastAPI server instead, measured
on 2026-12-16 at 297–416 ms to first audio (RTF 0.05–0.40) in `TTS_BENCHMARKS.md`. Kept here because the
version-friction and G2P notes below are still facts about the library, and because the voice-quality
observation is a person's, not a benchmark's.
- Import 0.8 s, **model load 0.77 s**. Output 24 000 Hz mono (voice `af_heart`).
- Greeting: **0.55–0.62 s** wall for 3.26 s audio (RTF ≈ 0.18);
  191-char reply: **1.51 s** for 10.9 s audio (RTF 0.138). Roughly **8× the CPU cost of Piper**, still faster than real time.
- Version friction seen live: 0.4.7 passes the `speed` input as int32 while this
  export declares float — inference failed until we cast it in the eval script.
  Harmless here, but it is an integration-maintenance signal.
- **Caveat**: `misaki` (the recommended en-US G2P) was not installed, so these
  samples used the espeak-ng fallback; real-world Kokoro quality is likely a bit
  better than the committed samples. Quantized exports (~80–92 MB) exist and
  would cut download size; we did not measure them.
- Voice: noticeably more natural/prosodic than Piper in the samples (subjective, by ear).

## Honest summary for the choice

| | Piper | Kokoro-82M (fp32) |
|---|---|---|
| First audio chunk (warm) | **0.054 s** (chunked API; 0.014 s on the short line when re-measured 2026-12-16) | ~0.55 s for a whole sentence on the retired library path (`create_stream` was never measured); **0.30–0.42 s** per sentence against the Kokoro-FastAPI server the product actually uses, re-measured 2026-12-16 |
| CPU cost (RTF) | **0.018–0.022**, and 0.013–0.031 on 2026-12-16 | 0.14–0.18 on the library path; 0.05–0.40 per request on the server (a fixed hop, not a rate) |
| Model footprint | **63 MB/voice** | 353 MB (fp32) for the library; **no local model at all** for the server path |
| Setup friction | none seen | dtype bug vs library version; misaki recommended for best quality |
| Voice quality (by ear, our samples) | good, neutral | **better prosody** (and likely better still with misaki) |
| Output rate | 22.05 kHz | 24 kHz |

Both are trivially resampled to our internal 16 kHz mono downlink buffer — the
adapter will use the same av resampler path already proven on the mic side.

**Recommendation as written on 2026-12-10 — superseded, and here is why.** It said "default to **Piper** —
its 54 ms first-chunk latency and ~0.02 RTF make it the natural fit", and kept Kokoro as an option. Piper
is still the cheapest engine this box has measured (**13.9 ms** to first audio on a short ack, RTF
0.013–0.031), and the product keeps it documented as the neutral fallback. What changed is the other side
of the comparison: the Kokoro costed at "1/8 the CPU cost" was the retired library path, and the engine
the default actually went to is **Goldfinch** (ADR-037's measured recommendation, shipped in ADR-058) —
**25 ms** to first audio, RTF 0.028–0.055 on CPU, no weight download, and `[laugh]`/`[sigh]`/`[breath]`
understood natively, which is the requirement the 2026-12-10 paragraph was not weighing. Kokoro-on-a-server
stays the option for someone who has a GPU box running one and wants its voice range. The pipeline shape the
paragraph predicted is exactly what shipped: phonemize → synthesis chunk stream → resample 22/24 kHz →
16 kHz mono into the downlink buffer, behind the generation-ID checks already in `SpeakPipeline`.

## Update (round 20): Piper adapter is now IN the product and live-verified

The Piper numbers above are no longer eval-only: `app/providers/tts/piper.py`
integrates `piper-tts==1.9.0` behind `LF_TTS_ENGINE=piper` (optional dependency,
`requirements-optional.txt`). Live in-app verification: voice auto-downloaded
(63 MB in ~1 s) inside the running server, loaded in 0.30 s, and a real qwen3.5
reply streamed to the WebRTC downlink — 222 non-silent server frames; the
loopback client decoded speech-shaped audio (RMS envelope with 13 word gaps,
pitch track wandering ~80–300 Hz — not the mock's fixed 220 Hz tone). Adapter
control run: 42-char sentence → 2.36 s of 16 kHz audio, first chunk 0.45 s
(cold load included), synth wall 0.48 s. Kokoro remains un-integrated.
Default engine is still the maintainer's call — `LF_TTS_ENGINE` defaults to unset.

## Update (round 35): Kokoro is now IN the product too, as a network server

The maintainer runs a **Kokoro-FastAPI** server ("Kokoro TTS API", openapi version 0.10.0), so the integration
shape changed: nothing downloads, nothing loads — `app/providers/tts/kokoro.py` talks to that box over
`LF_TTS_ENGINE=kokoro` + `LF_TTS_BASE_URL`. The server's surface was read from its own `/openapi.json`
(`/v1/audio/speech`, `/v1/audio/voices`, `/health`) before a line of adapter code was written, and the numbers
below are from that box, not the onnx eval above:

- `GET /v1/audio/voices` → **72 voices** plus the server's own `default_voice` (`af_heart`); `LF_TTS_VOICE`
  empty means "use whatever the server calls default", so the app never hardcodes someone else's default.
- `POST /v1/audio/speech` (`model`, `input`, `voice`, `response_format`, `speed`) with `response_format:"wav"`
  returns 16-bit mono **24 kHz read from the RIFF `fmt ` chunk** — never assumed. The header's declared
  data-chunk size is a **bogus placeholder** (`0x7FFFFFFF`/4294967295, so `wave.open` reports 2 147 483 647
  frames); the adapter searches for `data` *after* the `fmt ` chunk and clamps the slice to the bytes that
  actually arrived. `response_format:"pcm"` also answers 200 but with no rate to read, so the adapter asks
  for wav and trusts a header it can verify.
- Latency on this LAN: 19 chars → **0.393 s**, 140 chars (3 sentences) → **0.635 s**; the short line produced
  1.507 s of speech, so RTF ≈ 0.26 for the server leg. In-app through the product path: 4 sentences → 6 chunks
  / 78 415 samples = **4.90 s of 16 kHz audio in 0.838 s (RTF 0.17)**, and `tools/webrtc_loopback.py` reports
  **`RESULT: TTS DOWNLINK OK`** with 128 non-silent server frames matched by 128 voiced client frames and a
  5.12 s 48 kHz WAV at the listener.
- `speed` is sent as a **float** — the dtype friction noted above against `kokoro-onnx` 0.4.7 did not repeat
  against this server.
- No `streaming_audio` capability is claimed for this engine: it answers per request, one request per sentence,
  inside one `httpx.AsyncClient` context so an aclose() stops the next sentence rather than leaving one half-sent.

That is now a measured trade against Piper's 0.054 s first chunk: Kokoro-on-a-server costs no local model load
and no 353 MB of disk, but it costs a network hop per sentence and depends on a box you keep running. The
**product default is still unset** (`LF_TTS_ENGINE=""`): the maintainer chose the engine to build, not the engine to
ship by default. And no UI lists the 72 voices yet — voice selection stays an environment choice until that
feature exists.

**Corrected on 2026-12-16, because both sentences above are now false.** The shipped default is
`goldfinch` (`app/config.py`), per ADR-058; that decision is recorded rather than open. And voices are
selectable in the product: the Settings provider surface probes a voice list (`POST /api/v1/speech/voices`,
`GET /api/v1/speech/voices/{config_id}`) and the Speech Laboratory asks up to three voices to say the same
sentence and reports the timing per slot. What has not changed is that the **engine choice for this box is a
provider-config choice, not the default**: this machine currently speaks through the maintainer's LAN Kokoro server.

## Update (round 56): all three engines re-measured on this box, 2026-12-16

`backend/tools/tts_bench.py --engines=goldfinch,kokoro,piper --reps=5 --concurrency=1,4` run twice, at 16:40
and 16:52 local, against the same running services. Full tables in `TTS_BENCHMARKS.md`; the planning figures:

| engine | first audio, short ack | first audio, worst warm line | RTF | 4 sentences at once, worst |
|---|---|---|---|---|
| Goldfinch (CPU, shipped default) | **25 ms** | 95 ms | 0.028–0.055 | 254 ms |
| Piper (local CPU) | **14 ms** | 43 ms | 0.013–0.031 | 86 ms |
| Kokoro (maintainer's LAN server) | 366 ms | **416 ms** (p95 436 ms) | 0.05–0.40 | 1.61 s |

- The two sittings put **±60 ms** of run-to-run noise on every Kokoro figure and **±20 ms** on the local
  ones. That is why the worst warm line, not the best median, is the number used for the 500 ms budget.
- The round-35 single-shot probes (0.393 s for 19 chars, 0.635 s for 140) still describe that server's shape
  — cost grows with the sentence, not with the rate — but the honest planning band for it is
  **0.30–0.45 s per sentence**, and above 0.45 s the 500 ms first-audio target stops having margin.
- Not measured, and not claimed: listening quality (no sample was regenerated by this sitting; the files in
  `docs/samples/` are from 2026-12-10/11), the LAN box's GPU state, and any engine on a GPU. These remain
  CPU-and-LAN-hop numbers.

## Repro
`%TEMP%\vf-tts-eval\` — `eval_piper.py`, `eval_kokoro.py`, venv same dir, models
under `voices\` and `models\`. Eval artifacts intentionally not committed beyond
the four listening samples in `docs/samples/`.
