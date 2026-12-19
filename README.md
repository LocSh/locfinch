# LocFinch

![The LocFinch wordmark lockup: a finch singing over a microphone, with LocFinch beside it](frontend/public/brand/wordmark-1000.png)

**Talk to an AI from a browser, and hear it answer in a real voice.** Microphone audio streams to
the server over WebRTC, silence is detected locally, speech is transcribed, a language model writes
the reply, and a text-to-speech engine speaks it back to you while you are still talking. You can
interrupt the assistant mid-sentence and it stops speaking within about a second. Everything runs on
your machine; a hosted service is one URL away. Provider-independent by design: nothing here is tied
to Ollama, Piper, or one model.

Self-hosted, FastAPI + React, MIT-licensed (see [LICENSE](LICENSE)). The lists below describe what the
code does today. Where something is an estimate or was proven only against a stand-in, the line says so.

## Release 0.4.1 — cut 2026-12-18

The version this package reports (`GET /api/v1/version`, `GET /api/v1/system`, and the Diagnostics page)
is `0.4.1`. This is the review cut: the five items the maintainer's 0.4.0 review named, each one reproduced or
measured before it was touched.

- **A device command works on every LLM card, not only Ollama's.** A tool call arrived at the turn in
  whichever shape its adapter happened to collapse to, so on the OpenAI-compatible and Anthropic cards the
  guard received an empty tool name and answered `denied: unknown tool ''`. One shape now crosses that
  seam in both directions, including the history each server insists on (ADR-096). Broken argument JSON is
  refused rather than guessed at.
- **"Tool calling verified" means the server was actually asked.** The OpenAI-compatible probe had been
  sending Anthropic's tool card to a chat-completions endpoint that several relays accept and ignore. A card
  that has never been verified now gets no device tools at all, instead of a model improvising one.
- **An error message can no longer carry the key you typed.** `httpx` prints the request URL in its own
  exception text, and provider errors are quoted on screen and in diagnostics; those strings go through a
  scrubber now, while the address you typed stays visible so the message is still useful.
- **The host-name default resolves on Linux Docker too.** `host.docker.internal` is automatic on Docker
  Desktop and absent on native Docker, where the shipped Ollama default used to fail with a bare
  `ConnectError`; both compose files map it to the container's gateway.
- **The "slow STT" mystery has a name now: the host was busy.** Paired with `docker stats`, a 2 s clip
  decoded in 2.8–8.5 s while the *container* sat at 0.1–15 % CPU and the *host* ran at 88–100 % — that is
  starvation, not a broken decoder, so no refactor pretends to fix it. A decode-thread cap is offered as a
  mitigation, and `docs/VOICE_AUDIT_2026-12.md` keeps the measurements, including a correction to how this
  product describes itself: STT here is **segment** transcription and TTS is sentence-chunked delivery; only
  LLM tokens are genuinely streaming.

## Release 0.4.0 — cut 2026-12-17

The version this package reported at its cut (`GET /api/v1/version`, `GET /api/v1/system`, and the
Diagnostics page) was `0.4.0`, and it matched the newest dated section in [CHANGELOG.md](CHANGELOG.md) at
the time. It was a real version step, not a re-dated one: the tree that was published on 2026-12-15 as
0.3.0 contains **none** of the work below.

**Auth is on from the first request** (ADR-070, superseding ADR-060's dev-mode default): with no
`LF_ADMIN_TOKEN` the box generates a token into `admin_token` inside its data directory, keeps it across
restarts and demands it on every admin route, so `GET /api/v1/system` answers `auth: "token"` /
`auth_source: "generated"` and each new device pastes that token once at the home page's unlock card
(`python -m app.admin_token --show` prints it, `--rotate` replaces it). An open box still exists but only
if asked for by name (`LF_ALLOW_UNAUTHENTICATED=true`). The control socket no longer travels with a
session-lifetime secret in its address either: it opens on a single-use, 30-second pass (ADR-071), and
guessing the admin token is throttled per address (ADR-072). Stored provider credentials are logged as
events that name the kind and never the value (ADR-073). The whole posture — four adversaries, the surfaces,
and twelve numbered things that are **not** protected — is written down in [SECURITY.md](SECURITY.md), and
the dependency scan behind it is ADR-077.

**Home Assistant is now a gated, observable integration you configure by hand in the app.** Every tool call
passes one normalised Action that reads the model's arguments exactly once, so a call cannot widen its own
permissions or hide a target inside a `data` argument (ADR-069). What a command did is answered by
**reading the device back** rather than counting what the service API echoed — a real instance echoes an
empty list very often (ADR-093). The address, the access token and the list of domains the assistant may
touch are set on the **Home & devices** page, each labelled with where its live value came from; the token
is encrypted at rest and is write-only — no route, log or page can show it — and saving rewires the running
backend without a restart (ADR-094). Your instance's address is no longer in the committed compose file at
all.

**A provider that dies says so, in words, and stays answerable afterwards.** A dead model, ear or voice now
produces an event with a `stage` and a sentence a person can act on ("the voice engine could not be reached")
rather than an exception class or a spinner that never clears, and it never leaks the provider's address into
the browser (ADR-079, ADR-081, ADR-083). The Diagnostics page lists the last fifty failures the server still
remembers (ADR-085). The first sentence of a session got faster for the right reason: the speech model and
the voice weight are loaded when a call starts, not inside the first sentence (ADR-090, ADR-091), after the
"~0.8 s to a transcript" estimate was replaced by a measured decomposition (ADR-080, ADR-082).

**The interface was measured, not assumed.** No page scrolls sideways at 390, 768 or 1280 px (ADR-087); every
page has exactly one `<h1>`, every typed-into control has a programmatic name, and no text sits under 4.5:1
contrast (ADR-088); a keyboard user can skip the menu, state that changes on its own announces itself, and a
key is drawn as a key (ADR-089). Performance claims left the test suite and moved into the benchmark
documents that support them (ADR-075), and an LLM benchmark now refuses to print a number if something else
was holding the GPU when it started (ADR-092).

### What 0.3.0 already shipped — cut 2026-12-13, updated 2026-12-15

What a default deploy does now, with nothing installed by hand: it **listens** (faster-whisper `base.en`, CPU: a transcript
about 0.7 s after you stop talking, of which 0.17–0.31 s is measured decoding (the first
transcript of a call costs 1–3 s — docs/STT_EVALUATION.md) and
**speaks** (Goldfinch/flockspeech, 44 MB int8 ONNX inside the
wheel, 26 ms median first chunk on CPU — docs/TTS_BENCHMARKS.md), with Piper as the neutral fallback; it
opens on a set-up page of three category cards — listening, the brain, the voice — where each tool's own
name is the button and every category prints the default you can set (ADR-062, which superseded the
icon-row wizard of ADR-056); the addresses its own menu names answer when typed; and recordings are **retained by
count of sessions** — the newest `LF_RECORDING_MAX_SESSIONS` sessions (**20**) keep their two WAVs, older
finished sessions are swept at start-up and whenever a recording stops, a live session is never swept,
`0` keeps everything, and manual delete is still there.

The 2026-12-15 update on the same version number answers three things the maintainer asked for by hand: a long
spoken answer is heard from its first word to its last instead of jumping into the middle of a sentence
(ADR-066); the five speech cutoffs on the General settings page can actually be edited, and a value outside
the allowed range is named and refused rather than silently clamped; and the same page shows what each
provider configuration holds in GPU memory, with a button that asks the provider to free it and then reports
what the provider says is left afterwards (ADR-067).

**Not claimed, by either release**: TURN / trickle-ICE beyond a LAN, the Whisper ASR and Kokoro-FastAPI one-click
paths run live, MetaHuman pixel streaming, and any bound on disk **space** — the retention cap counts
sessions, not bytes and not calendar age (a known gap, on record). What **was** proven since 0.3.0, on a real installation, and is
claimed for 0.4.0: a browser microphone and speakers on the maintainer's own machine carried a spoken
conversation through this container against a **real Home Assistant instance**, a `light.living_room` was
toggled by voice, and the answer the model was given was the state read back from that device rather than what
the service API echoed (ADR-093). What that instance then taught us is in the changelog too: its address
answers `401` at the API root, and a revoked long-lived token makes every device read fail — which is why the
connection test now separates "the address answered" from "the token works" (ADR-094).

The port is still published on the LAN so a phone and a second PC work; what that does and does not protect,
in one honest list: [SECURITY.md](SECURITY.md).

## What it does today

**Real-time voice, both directions**
- Browser microphone uplink over WebRTC (one `recvonly` audio track per session), 48 kHz frames
  resampled to 16 kHz mono PCM. Sessions survive page changes; the header keeps showing the live id.
- Speech detection on the server with **Silero VAD** (a vendored ONNX model, MIT) — it reports
  "speech started/stopped" with millisecond offsets, and never invents words.
- **Barge-in**: start talking while the assistant is speaking and it interrupts. Three modes per
  profile — `smart` (default, ~400 ms of sustained speech), `aggressive` (immediately), `disabled`.
  Audible assistant speech stops within ~1 s and queued speech is dropped.
- **A long reply is heard in full.** The speech engine is paced, not discarded: the downlink keeps at most
  five seconds of unplayed audio buffered and asks the pipeline to wait before synthesizing more (ADR-066),
  because a local voice renders a paragraph many times faster than you can hear it. A 45 s ceiling stays as a
  last resort against a producer that ignores that signal. Two counters on the Microphone & speakers page
  keep the two kinds of lost audio apart — audio **you interrupted**, which is what a barge-in is supposed to
  do, and audio **the assistant lost**, which should read `0.00` — answered by
  `GET /api/v1/webrtc/stats/{session_id}` as `out_flushed_seconds` and `out_dropped_seconds`.
- **The speech cutoffs are yours to edit.** The five Silero VAD values (start, end, silence that ends speech,
  longest utterance, pad) are editable on the General settings page; what you type stays in the box while the
  page keeps re-reading the server, an unsaved row says so beside its allowed range, and a value outside that
  range is sent as typed and refused in the backend's own words rather than clamped behind your back. The
  ranges on the page are read from the same table the backend validates against (`core/vad.py`), so they cannot
  drift apart.
- Server-side recording of every call: two honest 16 kHz mono WAVs per session (`mic.wav`,
  `assistant.wav`, never one mixed file), listed and downloadable, with an explicit delete that
  confirms and refuses while a session is still recording. Retention is a shipped policy (ADR-059,
  2026-12-13): the newest `LF_RECORDING_MAX_SESSIONS` sessions (**20** by default) keep their audio
  and older finished sessions are swept at start-up and whenever a recording stops; the cap is counted
  in sessions, not bytes and not calendar age, and `0` turns it off.
- Live counters and level meters on the Audio page (real server numbers, WebAudio RMS; a silent
  stream shows a flat bar), plus input-device and output-device selection and 0–2× input gain.

**Speech recognition (STT)**
- **faster-whisper** (1.2.1) answers with **segments**, not partials: every transcript line names its
  engine and model. Batch Whisper is not streaming recognition, and the UI says so on the option card.
- The speech engines **ship on** (ADR-058, 2026-12-13): the defaults are `faster_whisper` for listening and
  Goldfinch (flockspeech) for speaking, and the default image installs both plus Piper as the neutral fallback.
  Set either variable empty to turn that direction off; `mock` is a deterministic test engine — labelled, and
  never a voice.

**The brain (LLM)**
- **Ollama** is the first-class adapter: streaming tokens, clean cancellation on interrupt, and model
  capabilities read from `/api/show` rather than guessed. The `openai_chat` adapter talks to any
  OpenAI-compatible `/v1` server you point at (a local llama.cpp, vLLM or LocalAI box, or a hosted one).
- Assistant **profiles** carry system prompt, generation settings (temperature, top_p/top_k, repeat
  penalty, max tokens, seed, thinking), conversation depth, VAD overrides, and the model each profile
  names; deleting a profile with history is a two-step confirmation and never wipes sessions silently.
- **Its memory is visible, and freeable** (ADR-067). The General settings page lists every provider
  configuration with what **that provider** reports it is holding — Ollama answers from its own `/api/ps`, and
  a provider that says nothing about its memory says so in words instead of printing `0.00 GB` as though that
  were a measurement (`GET /api/v1/system/llm-loaded`). `Free this provider's memory` asks the provider to let
  go (Ollama: `keep_alive: 0`) and then **re-reads** and prints what the provider now reports, typically
  `unloaded 1 model(s): the provider now reports 0.00 GB held, down from 4.22 GB`
  (`POST /api/v1/system/llm-unload`). The app never claims a byte came free; it reports what the provider said
  afterwards. A freed model loads again by itself on the next reply to that provider, which pays the load time
  once.

**The assistant's voice (TTS)**
- **Piper** (local, voice `.onnx` downloads once, ~63 MB, MIT) and **Kokoro-FastAPI** (a server on your
  network; its 72 voices and its own `default_voice` are read from the server) are both live-verified
  end to end through the WebRTC downlink. `mock` plays 220 Hz tones and is labelled *not speech*.
- **Goldfinch (flockspeech)** is the shipped default voice: two voices as int8 ONNX inside the wheel, CPU-only,
  with native `[laugh]`/`[sigh]`/`[breath]` markers rendered only because that engine advertises them. The voice
  is chosen per profile and can change mid-conversation, the dropdown lists what the running engine actually
  has (`GET /api/v1/speech/voices/{config_id}`), and a name is matched however that engine spells it
  (ADR-064, ADR-065). A Piper weight fetched inside the app lands in the data volume, so it survives a rebuild.
- A speech-direction layer (`natural`, `expressive`, `professional`, `custom`) shapes how replies are
  written for the voice; markers are rendered only where an engine advertises them.

**Setup, hardware and one-click installs**
- The app **opens on the setup page**. It asks one question — Local AI / Hosted AI / a mix — and the three
  category cards under it (listening, the brain, the voice) then hold only what that choice allows. Each tool
  is a button carrying its own name with its details in a panel it opens, and each category prints the default
  you can set (ADR-062). Each option card says whether it runs on this machine or is hosted, and what it must
  be given.
- It scans this machine for services you already run (`GET /api/v1/providers/discover`, parallel probes,
  short timeouts, read-only) and answers "what can this machine run" (`GET /api/v1/system/hardware`) in
  plain words, with the arithmetic printed next to every size call. Speed is not one of those numbers.
- One-click set-up: an Install button renders the exact command and starts that one service, and the app
  reports it installed only after it answers.
- Local LLM options offered besides Ollama: **llama.cpp, LM Studio, KoboldCpp, GPT4All, vLLM, LocalAI** —
  each checked against the `openai_chat` adapter's contract. Offering an option is a claim about its
  OpenAI-compatible route; the app does not claim to install them for you.

**Home Assistant**
- The assistant can act as an agent in your smart home (`GET /api/v1/ha/entities`, one allowlist per
  profile that narrows actions only, and a per-profile "ask first" list that parks a call until you
  approve or deny it in the browser). Proven first against a contract-faithful fake, then by voice against a
  real Home Assistant on the maintainer's LAN, with the outcome read back from the device instead of trusted
  from the request that was sent (ADR-093). The address, the token and the device list are set inside the app
  on the **Home & devices** page, and its connection test names the part that failed rather than reporting a
  generic failure (ADR-094).

## What is not built yet
- **Unreal MetaHuman avatar / Pixel Streaming** — not started. The app shows an honest notice, not a
  placeholder.
- **TURN (crossing NAT)** — config knobs exist and are documented, untested here. Same-machine and
  plain LAN calls work.
- **Home Assistant past one LAN instance** — one real instance has been driven by voice and read back from
  the device. A second instance, scenes, and an HTTPS endpoint have not been tried. The live state push over
  the Home Assistant websocket has not been re-proven on a real instance since that instance began refusing
  the token stored for it, which is the case the connection test now reports as an authentication failure
  rather than an unreachable address (ADR-094).
- **Streaming speech recognition** — deliberately absent. Segments are what the shipped STT produces.
- **Cloud providers** are supported only as OpenAI-compatible endpoints; there is no vendor SDK in the
  core and no credential store beyond the reserved DB table.

## Requirements

| Needs | What |
| --- | --- |
| Operating system | Windows (everything here was verified on it), Linux or macOS |
| Python | 3.12+ (the dev box runs 3.14). The compose image runs `python:3.12-slim`. |
| Node | 18+ for the UI (the dev box runs Node 24 / npm 11) |
| Browser | Chrome or Edge with a working microphone. `setSinkId` (output-device selection) wants Chrome/Edge. |
| Backend core | `backend/requirements.txt`: fastapi, uvicorn[standard], pydantic, pydantic-settings, aiosqlite, httpx, websockets, cryptography, structlog, aiortc, av, onnxruntime, numpy — all pinned to the versions verified here |
| Opt-in engines | `backend/requirements-optional.txt`: faster-whisper 1.2.1, piper-tts 1.9.0 (install only the one you enable) |
| A model to talk to | Ollama running with at least one chat model (`ollama pull qwen3.5:latest` is enough), or any OpenAI-compatible `/v1` endpoint |
| Docker | optional — only for the compose deployment below |

Hardware: a quantised 8–9 B model is a few GB of weights and runs on a 24 GB GPU with room to spare;
Piper and Whisper-sized models are small. The wizard's hardware card tells you what your box fits before
you pick anything, and [docs/HARDWARE.md](docs/HARDWARE.md) is the same note for the dev box. Nothing here
is a hard minimum: the app runs with STT and TTS switched off and answers as text only.

## Run it (development)

```
# 1. Backend, from the repo root
cd backend
python -m venv .venv
.venv/Scripts/activate                          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000                # http://127.0.0.1:8000

# 2. Frontend, separate terminal
cd frontend
npm install
npm run dev                                     # open http://localhost:5173
```

Engines ship on by default (ADR-058, the maintainer's pick on 2026-12-13): the defaults are
`LF_STT_ENGINE=faster_whisper` and `LF_TTS_ENGINE=goldfinch` (flockspeech — expressive, CPU-only,
its two voices live inside the wheel), and the default image installs faster-whisper, flockspeech
and Piper, so a first run listens and speaks. `pip install -r requirements-optional.txt` is what
the dev box needs for those same engines. Set either variable **empty** to run text-only; to keep
a lean image, build with an empty `OPTIONAL_ENGINES` and the app then reports the engine it was
asked for as not installed, exactly as its own connection test states it.

## Deployment (Docker)

```
cp .env.example .env                    # fill it in; the compose files read it
docker compose build                    # the default image carries the shipped engines
docker compose up -d                    # listens + speaks out of the box; open http://localhost:8000
docker compose -f docker-compose.yml -f docker-compose.audio.yml up -d   # same engines, pinned versions + volume cache
```

The image was **built and the container booted** on this machine (round 35): `GET /api/v1/healthz`
answers 200 from the host and from the image's own healthcheck, the VAD model loads inside it on
Python 3.12, and the voice-ready overlay above carries faster-whisper plus Piper — Whisper segments and
a spoken reply came back through the same WebRTC path a browser uses, against the container. Weights and
the Piper voice download once into the named volume and persist across restarts. What that boot did not
cover: TURN (crossing NAT) and a real Home Assistant. The one-click Install cards write the same shape
into a compose file the app itself creates — `docker-compose.services.yml`, generated at install time in the
app's own folder, not a file this repository ships — and only call a service installed once it answers.

## Configuration

Copy `.env.example` and read [docs/CONFIG.md](docs/CONFIG.md): every setting is documented there, and
a drift test fails if the docs and the code disagree. Names carry the `LF_` prefix. Two choices matter
first:

- **Admin token (`LF_ADMIN_TOKEN`)** — optional, because the app makes one when you do not
  supply it (ADR-070). The posture is visible, not guessed: `GET /api/v1/system` answers
  `auth: "token"` with `auth_source: "env"` / `"file"` / `"generated"`, or `auth: "dev"` only
  when `LF_ALLOW_UNAUTHENTICATED=true` says so. To choose the value yourself: print one
  (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), put that one line in a `.env` **in
  the folder you launch from**, then have the browser send it once
  (`localStorage.setItem('vf_admin_token', '<token>')`, then reload). To read or replace a
  generated one: `python -m app.admin_token --show` / `--rotate`. Full steps:
  [docs/USER_GUIDE.md](docs/USER_GUIDE.md); the limits of this design: [SECURITY.md](SECURITY.md).
- **Home Assistant token** stays in the backend only; no route returns it, logs it, or sends it to the
  browser.

## Repository map
- `backend/` — FastAPI orchestration engine: events, sessions, providers, DB, WebRTC
- `backend/requirements.txt`, `backend/requirements-optional.txt` — what to install, and when
- `frontend/` — React + TypeScript + Tailwind UI; `frontend/public/brand/` carries the generated brand sizes
- `docs/` — [USER_GUIDE](docs/USER_GUIDE.md) (what works, how to run it), [CONFIG](docs/CONFIG.md), [API](docs/API.md), [EVENT_PROTOCOL](docs/EVENT_PROTOCOL.md), [HARDWARE](docs/HARDWARE.md), [BENCHMARKING](docs/BENCHMARKING.md), [EXPRESSIVE_SPEECH](docs/EXPRESSIVE_SPEECH.md), [STT_EVALUATION](docs/STT_EVALUATION.md), [TTS_EVALUATION](docs/TTS_EVALUATION.md), [TTS_PROVIDER_COMPARISON](docs/TTS_PROVIDER_COMPARISON.md), [TTS_BENCHMARKS](docs/TTS_BENCHMARKS.md), and `docs/samples/` with the eight clips the speech documents are about
- [SECURITY.md](SECURITY.md) — the threat model, and the list of what this design does **not** protect
- [CHANGELOG.md](CHANGELOG.md) — release by release, what changed and what it was proven against
- `Dockerfile`, `docker-compose.yml`, `docker-compose.audio.yml` — deployment. The installer cards generate a fourth file, `docker-compose.services.yml`, at run time; it is gitignored, so a clone will not have it until a card writes one
- `LICENSE`, `.env.example`, `.gitattributes`

The icon and logo art the wordmark and the app icons were generated from (`Logo.png`, `Icon.png`,
`Compact logo.png`) sits beside the maintainer's copy and is not committed; the sizes the UI and the docs
actually use are generated from them into `frontend/public/brand/`, and those generated files are what this
repository carries (ADR-047).

## What a clone does not contain, and why these documents still name it

This repository is the product. The working record behind it stays in the maintainer's copy and is not
published here: the architecture note, the decision log that the `ADR-0xx` numbers quoted in code comments
and in these documents come from, the known-issues list (the `KI-N` markers), the round-by-round working log
(the `round NN` numbers the changelog and the evaluation notes date themselves by), the plan and the spec,
the benchmark harnesses under `backend/tools/`, and the backend test suite. So where a document says
"measured with `tools/tts_bench.py`"
or "recorded as KI-9", it is telling you where a number came from, not handing you the file. The
measurements themselves are published, with the hardware they were taken on.

## Verification

What a clone can check on its own: `cd frontend && npm ci && npm run build`, which type-checks the UI and
builds it, and `docker compose build && docker compose up -d` from the repository root, which is the
deployment described above. What the maintainer runs before every release, and what the claims in these
documents rest on, is a **606-test** backend suite, including drift guards that read the documents and diff
them against the running app: every route the README and the user guide mention must be a route the app
exposes, every `LF_*` name they print must be a setting that exists, and the release number must agree
between `CHANGELOG.md`, `app/__init__.py`, this README, the user guide, and what
`GET /api/v1/version` answers.

## Reports and contributions

Open an issue with the command you ran, what you expected, and what you saw. Two things name a failure
faster than a description does: what `GET /api/v1/version` answers, and the provider-failure list on the
Diagnostics page, which says which engine died and at which stage.
