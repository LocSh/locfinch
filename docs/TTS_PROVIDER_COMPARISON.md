# TTS_PROVIDER_COMPARISON.md — candidates for the expressive-speech priority feature

Date: 2026-12-11 for the research sweep; every **[M]** cell was re-measured on this box on
**2026-12-16** (two sittings, 16:40 and 16:52, ranges widened to cover both). Two kinds of numbers
appear, always marked: **[M] = measured on this box** (`tts_bench.py`, see docs/TTS_BENCHMARKS.md) and
**[C] = vendor claim, not reproduced here**. Never is a [C] number presented as this machine's performance.

## Qualification lenses (the directive's requirements)
1. **CPU-only** — runs acceptably with no GPU at all.
2. **GTX 1080 Ti (Pascal)** — compute capability 6.1: **no BF16, no Flash-Attention v2
   (needs sm80+), no serious Tensor-Core benefit**. Any "recommended: bf16 + flash-attn +
   tensor cores" path is a disqualifier for the maintainer's box, not a footnote.
3. Maintenance (still developed), streaming/low-TTFA shape, size, license, Docker feasibility.

| Candidate | size | license | maintenance | expressive directives (native) | CPU-only | 1080 Ti Pascal | in LocFinch | bench |
|---|---|---|---|---|---|---|---|---|
| **GoldfinchTTS (flockspeech 0.2.3)** | ~44 MB int8 ONNX per voice | Apache-2.0 lib + weights trained on Amaai **DisfluencySpeech** (dataset license needs review) | live (v0.1, one month old, ~70 PyPI downloads — alpha) | **yes: `[laugh] [sigh] [breath] [lipsmack] [throat] [noise]`** (gasp absent → engine approximates) | **yes — built for it** (CPU ONNX, `max(1,min(4,cpu))` threads) | n/a — CPU-only, Pascal irrelevant | **adapter built + live-probed** | **[M]** TTFA 25–107 ms, RTF 0.028–0.096 (re-measured 2026-12-16, two sittings) |
| **Piper 1.9.0** | 30–60 MB ONNX | Apache-2.0 model/code; per-voice weights vary | active project | none | **yes — designed for CPU** | irrelevant | adapter live-verified (round 20) | **[M]** TTFA 14–50 ms, RTF 0.013–0.033 (re-measured 2026-12-16, two sittings) |
| **Kokoro-FastAPI (LAN server)** | 82M Kokoro weights (FFN-style, ONNX on server) | weights Apache-2.0 (efrog); server code MIT-family | active | none (plain text in; server has no tag vocabulary) | server itself ONNX-capable; here it runs on the LAN box | server GPU state not observable from here — no claim | adapter live-verified (round 35), 72 voices | **[M via LAN]** TTFA 297–416 ms, RTF 0.05–0.40 (re-measured 2026-12-16, ±60 ms run to run) |
| **Chatterbox-Turbo 350M / Nano 110M** (Resemble, MIT branch) | 350M / 110M | **MIT** (Nano/Turbo lineage) | active (2025+) | **yes: `[laugh] [chuckle] [cough]`** in prompts | vendor **[C]**: `device="cpu"` ≈ 3× realtime on 8 cores | not proven: family's big variants assume CUDA/bf16; Nano/Turbo CPU path avoids the question | **not installed** (torch pin conflicts with this Python 3.14 env) | not measured here — **[C] only**; kept as the documented follow-up candidate |
| **Qwen3-TTS 0.6B / 1.7B** | 0.6B / 1.7B + FLUX-style token decoder | Apache-2.0 | active (2025) | no tags — **instruction-driven style** ("say … in a excited whisper"), i.e. style steering, not inline events | **[C] dead on arrival**: community CPU runs ~43 s per sentence | **excluded**: recommended path is bf16 + flash-attn CUDA (sm80+); Pascal can't run the advertised path | not installed | vendor demos only [C] |
| **Orpheus 3B** | 3B VLLM-based | open-weights but… | **frozen — repo last touched April 2025** | tags (`<sigh>`-style) but no maintenance | Triton/CUDA-first; no CPU path shipped | **excluded** (bf16/Triton stack) | not installed | [C] only, unverifiable freshness |
| **Dia / Dia2 (nari-labs)** | 1.6B / 1.9B | Apache-2.0 | active | **yes: `(laughs) (sighs) (gasps)` inline** | pytorch reference impl, VRAM-hungry; no CPU real-time claim | CUDA-first (bf16) — Pascal marginal at best, unproven | not installed | [C]/none |
| **VibeVoice-Realtime-0.5B (Microsoft)** | 0.5B (7B variant is gated) | MIT (0.5B) | active (2025) | **no laugh-type tags** (speaker-conditioned, not evented) | vendor **[C]**: ~300 ms TTFA "realtime" claim, streaming | CUDA/bf16 assumed in code path — Pascal unproven | not installed | [C] only |
| **CosyVoice2 / Fun-CosyVoice3 (Alibaba)** | 0.5B-class flow-matching | Apache-2.0 | active | **yes: `[laughter] [sigh] [breath]`** verified in the tokenizer source (not marketing) | partial: ONNX export exists for parts; CPU realtime unproven **[C]** | CUDA-first (bf16 + flash-attn in recipes) → Pascal excluded for the advertised path | not installed | [C]: 150 ms bi-streaming claim |
| **Pocket TTS (Kyutai)** | ~100M class | code MIT, **weights CC-BY-4.0** (attribution on the wire) | active | no event vocabulary (style via config/clone) | vendor **[C]**: CPU-first design, ~200 ms TTFA claim | CPU-first → Pascal irrelevant if true | not installed | not measured — [C] |
| NeuroVoice | — | — | **vaporware** (no working repo/weights — rejected in research sweep) | — | — | — | never considered | — |

## Verdicts (ADR-037)
- **Primary expressive engine now: Goldfinch** — the only *installed + measured* engine with
  native laughs, and it wins the latency table outright (acks answer in 25 ms CPU on the
  2026-12-16 sitting; 18–36× faster than real time; the native-tagged line 88–107 ms TTFA across
  that day's two sittings). Costs: alpha youth, 2 voices,
  English-US, weak `[sigh]`, no `[gasp]` (approximated), GPL-3.0 phonemizer/espeak-ng in the
  dependency chain, DisfluencySpeech training-license review pending (the maintainer's known-issues list).
- **Fallback / neutral: Piper** — same speed class, zero expressiveness (word-form
  approximations only), broad multi-language voice catalog, mature project.
- **LAN option: Kokoro server** — 72 voices, proven end-to-end, but **0.30–0.42 s** whole-sentence
  TTFA on 2026-12-16 (±60 ms run to run, p95 up to 436 ms — inside the 500 ms budget, not comfortably),
  **1.3–1.6 s** to first audio when four sentences are in flight, and no expressive vocabulary; fine
  for a neutral bulk voice on a dedicated box. This project's own box currently speaks through one.
- **Follow-up candidate: Chatterbox-Nano/Turbo** — MIT, native `[laugh]/[chuckle]/[cough]`,
  CPU-friendly by design, but its torch pin clashes with this Python 3.14 venv and **no number
  from it has ever been measured here**. It gets installed and benched only on the maintainer's opt-in.
- **Not viable on this box / the 1080 Ti:** Qwen3-TTS (CPU dead, bf16 path excludes Pascal),
  Orpheus (frozen + CUDA), Dia (CUDA-first, unmeasured), CosyVoice (bf16 recipes),
  VibeVoice (bf16 assumed, no event tags). Their vendor latencies stay [C] labels.
- **Data lead for later fine-tuning:** NonverbalTTS dataset (arXiv 2507.13155) — nonverbal
  vocalization training data, not a model.

## Sweep 2 — read 2026-12-13: the maintainer's TTS list

The maintainer dropped a community list in (the r/LocalTextToSpeech "my TTS list of 2026" thread, kept
verbatim as `frontend/tts list.txt` (untracked on disk: a community list kept so a reader can find the
lead itself, not adopted into the repo), ~33 local + ~18 cloud entries. A community list is a **lead,
not a source** — it names projects, marks none of them by what a local-first box can do with them,
and some of its attributions are wrong (it credits Chatterbox to "mythical-ai / stASIA-art"; the
upstream is Resemble AI's `resemble-ai/chatterbox`). So sixteen of its entries were opened, one
dated record each, and every record says the same five things in the same order: the network surface
the project's **own** docs name (method + path), what those docs state about CPU and about Windows,
only an image upstream itself publishes, the code **and** weight licence, and one class from
ADR-055: `openai_speech_compatible` / `other_http_api` / `library_only` / `heavy_gpu` /
`blocked_license`. The pages were read, not remembered; the raw fetch dumps that made up the evidence
were scratch files and are not kept here — what survives is one dated row per project, so a reader
re-checks a claim at the project's own URL, not at a snapshot of its README. Nothing here is a recommendation to install; the shipped TTS engine stays the
maintainer's gate (ADR-007 / ADR-037) and is untouched by this sweep.

### One step from a card — the speech route this build already speaks (`openai_speech_compatible`)

- **ZONOS2 (Zyphra) / zonos2.cpp** — https://github.com/Zyphra/ZONOS2 + https://github.com/Zyphra/zonos2.cpp
  read 2026-12-13. The reference server documents `POST /tts/generate` and `GET /tts/capabilities`;
  **both** the reference server and `zonos2.cpp`'s own `zonos2-server` document an OpenAI-shaped
  `POST /v1/audio/speech` (model / input / voice / response_format), streaming 44.1 kHz PCM. CPU
  and Windows both stated: the same GGUF files "run on CPU, CUDA, Apple Metal, Vulkan", with a
  prebuilt Windows x64 (Vulkan) build (SmartScreen `Unblock-File` step documented). Sizes q4_k ≈
  4.9 GB → f16 ≈ 15.3 GB. Code MIT, weights Apache-2.0. No image published by upstream.
  **Not a card this round:** its docs never name `GET /v1/models`, and that is exactly what
  `providers/tts/openai_compat.py` probes to decide a connection works. Verify that route, then the
  card is a two-line SPEC entry with the adapter this build already ships.
- **Supertonic / Supertonic 3 (Supertone)** — https://github.com/supertone-oss-archive/supertonic
  read 2026-12-13. **The project is archived** ("development and support have ended"; code and
  weights moved to the `supertone-oss-archive` org/namespace). `supertonic-py` `supertonic serve`
  documents both a native `POST /v1/tts` and an OpenAI-compatible `POST /v1/audio/speech`; ONNX
  Runtime, "no GPU required", runs on desktop/mobile/browser/Raspberry-Pi-class hardware; 99M
  open-weight checkpoint, 31 languages, 10 inline expression tags (`<laugh>`, `<breath>`, `<sigh>`),
  studio-grade 44.1 kHz 16-bit WAV, preset voice styles (M1–M5 / F1–F5). Sample code MIT, **model
  weights OpenRAIL-M** (restrictions to review before this app ships voice from it). Same parking
  note as ZONOS2: the speech route is documented, `GET /v1/models` is not, and archived code is
  nobody's to fix here.

### A server exists, but it speaks a route this build has no adapter for (`other_http_api`)

- **GPT-SoVITS** — https://github.com/bilibili/GPT-SoVITS (the official repo; GitHub API read
  2026-12-13: MIT, 64,585 stars, pushed 2026-11-11, not archived). README's install tables state
  Windows support (integrated Windows package, `install.ps1 --Device CU126|CU128|CPU`, tested
  win≥10) and a CPU row; it also links a published Docker Hub image (`xxxxrt666/gpt-sovits`) and a
  docker-compose whose service tags are **CUDA**-specific. Its API docs name an inference API on
  port **9880** (`/tts`-style routes), not `/v1/audio/speech`. Hard gate for this house regardless:
  it needs a **trained** GPT+SoVITS checkpoint plus reference audio before it can speak at all —
  nothing to "one-click and configure" on a fresh box. Languages on its own list: en/ja/ko/Cantonese/zh.
- **CosyVoice (FunAudioLLM)** — https://github.com/FunAudioLLM/CosyVoice read 2026-12-13. Ships its
  own HTTP/gateway server (not OpenAI-shaped); its Docker path builds the image locally
  (`docker build --tag cosyvoice:v1.0`) — **no prebuilt image published**, so this house could only
  ever offer it in manual mode. CPU/Windows: not stated in the docs read. Weights have their own
  licence terms; bf16 recipes assume a modern GPU (already "not viable" in sweep 1).
- **Qwen3-TTS (Alibaba/Qwen)** — https://github.com/QwenLM/Qwen3-TTS read 2026-12-13. Apache-2.0
  code and weights, 10 languages, and the docs **do** name built-in voices (`speaker="Vivian"`,
  `model.get_supported_speakers()`). But the only server its README starts is a **Gradio demo**
  (`--ip 0.0.0.0 --port 8000`), the vLLM-Omni path is offline-only ("online serving will be
  supported later"), and every example loads `device_map="cuda:0"`, `dtype=torch.bfloat16` with
  FlashAttention 2 — no CPU path documented, and Pascal (this box's 1080 Ti) cannot do the bf16
  path. Consistent with sweep 1's "not viable on this box".
- **Pocket TTS (Kyutai)** — https://github.com/Kyutai/pocket-tts read 2026-12-13. Own HTTP server:
  `POST /tts` multipart, 24 kHz WAV, ~250M params, CPU-friendly by design, docs site
  https://kyutai-labs.github.io/pocket-tts/ and the voice names it lists (alba, estelle, lola,
  marius, …). Not OpenAI-shaped, so no adapter here — and its HF weights are gated with
  prohibited-use terms on top of MIT code, so any voice from it needs the same licence review as
  OpenRAIL-M models.
- **OmniVoice (k2-FSA)** — https://github.com/k2-fsa/OmniVoice read 2026-12-13. Apache-2.0
  code/weights; the docs start a **Gradio demo** only (`cuda` / `mps` / `xpu`), no REST surface.
  A lead, not an offer.

### No network surface documented at all (`library_only`) — can't be a wizard card, only a lead

- **Chatterbox, Chatterbox Turbo 350M, Chatterbox Nano 110M, Multilingual V3 (Resemble AI)** —
  https://github.com/resemble-ai/chatterbox read 2026-12-13. Library + Gradio demos, pip package
  `chatterbox-tts`; **no server, no endpoint** in its own docs. CPU stated for Nano ("3× realtime
  on 8 cores"); Windows **not** stated (tested Python 3.11 / Debian 11). Code MIT, weights MIT.
  The repo carries an August-2026 banner: "Chatterbox is retired research… no support, updates, or
  paid tier" — and the Perth neural watermark survives MP3 recompression (already on the maintainer's known-issues list
  fact in sweep 1). Zero-shot cloning is `audio_prompt_path`, so any voice here is user-supplied.
  Sweep 1's follow-up candidate stays a follow-up: still no measured number from this box.
- **Neutros Neuphonem / "NeuTTS Air"** — https://github.com/neutros/neuphonem read 2026-12-13.
  Python library (`NeuTTSAir`), **no HTTP server**; README's own words: "runs efficiently on CPU"
  (not benchmarked), 0.4B "0.6GB VRAM", 600+ voices across 18 languages, and it **names** voice
  presets ("female_speaks / male_speaks / …" plus a Hugging Face voice catalogue). License is its
  own **NeuTTS Open License v1.0**, not MIT — read before shipping a voice. Active: pushed 2026-12-05.
- **Dia / Dia2 (Nari Labs)** — https://github.com/nari-labs/dia + https://github.com/nari-labs/dia2
  read 2026-12-13. Apache-2.0 code **and** weights; library/CLI/Gradio only — Dia2's README lists a
  "TTS Server: Real streaming support" as *upcoming*, not shipped. CPU: Dia "has been tested on
  only GPUs (pytorch 2.0+, CUDA 12.6). CPU support is to be added soon"; Dia2's CLI "auto-selects
  CUDA when available (otherwise CPU)" but requires CUDA 12.8+ drivers. Windows not stated. ~4.4 GB
  bf16 for 1.6B, English only, WAV, and **no built-in voice names** — "you will get different
  voices every time" unless you supply an audio prompt or fix a seed.
- **Bark (Suno)** — https://github.com/suno-ai/bark read 2026-12-13. MIT code and weights; library
  only (`generate_audio`, notebooks, HF Space). CPU stated ("tested and works on both CPU and
  GPU", "10× speed-up on CPU" wording, small-model/offload knobs); Windows not stated. Effectively
  frozen (last push 2024-08-19). Presets are documented (100+ speaker presets). No HTTP surface —
  bark.cpp/mlx_bark/Barkify document one either.
- **OuteTTS** — https://github.com/edwko/OuteTTS read 2026-12-13. No server of its own: backends
  `LLAMACPP_SERVER` / `LLAMACPP_ASYNC_SERVER` attach to a **separate llama.cpp server** (its routes,
  not OuteTTS's). Apache code, **CC BY-NC-SA 4.0 weights**, "only one default English voice… for
  testing", ~42 s single-run ceiling. Lead only.

### Blocked by licence, not by hardware (`blocked_license`)

- **F5-TTS (SWivid)** — https://github.com/SWivid/F5-TTS read 2026-12-13. Code MIT, **pre-trained
  models CC-BY-NC** ("due to the training data Emilia") — research-only. Its network surface is a
  Gradio server (`--port 7860`), no REST API; no CPU/Windows statement (install tabs: NVIDIA CUDA,
  AMD ROCm "Linux only", Intel XPU, Apple Silicon). Zero-shot: needs reference audio + transcript,
  so no built-in voice names.
- **Fish Speech / OpenAudio (Fish Audio)** — https://github.com/fishaudio/fish-speech read
  2026-12-13 (GitHub API: 34,147 stars, pushed 2026-12-07; the repo's licence is its own
  "Other", i.e. the Fish Audio Community/Research terms, not MIT/Apache). Documents a
  Docker API server on :8080 with a `/ui` and a references-add path, plus model dirs
  (`drama-3`, `s2-pro`) fetched with `hf download`; serving guidance points at SGLang-Omni / vLLM-Omni.
  Not offered here: the research-only weight licence is the gate.
- **OuteTTS** sits in the class above *and* here: Apache code, CC BY-NC-SA weights. Same for
  **Supertonic** (OpenRAIL-M) and **NeuTTS Air** ("NeuTTS Open License v1.0") — each needs its own
  licence read before this app ships a voice from it; none is offered today.

### Deliberately not servable today (`heavy_gpu`)

- **VibeVoice (Microsoft)** — https://github.com/microsoft/VibeVoice read 2026-12-13. MIT code and
  weights, **but** `docs/vibevoice-tts.md` says "Installation and Usage: Disabled due to widespread
  misuse" and the VibeVoice-Large row is "Disabled" — the flagship TTS path cannot be run as
  documented. The 0.5B realtime model ships only a local websocket demo (no port/path documented);
  the only CPU engine is ASR-side (`VibeVoice-ASR-BitNet`, "RTF < 1 on 3+ CPU threads"), and the
  docs add "not recommended for commercial… research and development purposes only".

### Rest of the list: leads this sweep did not open

StyleTTS2, sanoTTS, Leokani-tts, OuteTTS-adjacent llama.cpp variants, XTTS (NC), Pocket-class
clones, Spark-TTS, Parler, MeloTTS (unmaintained), IndexTTS, Higgs Audio, Tontaube (restrictive),
Audio8-TTS-0.6B, Ming 3.0, Goldfinch (already in-house since sweep 1), Kokoro (already in-house).
They stay names with no claim attached — a sweep row costs reading the project's own docs, and no
row means no statement, not a pass.

## What this sweep changed in the house

Nothing shipped: no new SPEC card, no engine change. The gate that made that the honest answer is
ADR-051's rule — an option is offerable when this build's **adapter** can drive it, and the
`openai_compat_tts` connection test probes `GET /v1/models` while ZONOS2 and Supertonic document
`POST /v1/audio/speech` plus their own capability route (`GET /tts/capabilities`) and never name
the listing route. Those two are one verified route away from being cards on the adapter this
house already ships; everything else is a library, a GPU-only path, a research-only licence, or a
different server dialect that would need a new adapter class (its own entry in
`app/core/installs.py` and a provider module under `app/providers/tts/`).

## What changes if the maintainer switches engines
Nothing in the speech layer: presets, markers, approximation rules and interruption all live
in the provider-independent engine (ADR-036). A provider's own `expressive_tags()` +
`TTSCap.EXPRESSIVE` are what make the capability badges on the Speech page honest.
