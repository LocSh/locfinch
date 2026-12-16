![The LocFinch wordmark lockup: a finch singing over a microphone, with LocFinch beside it](frontend/public/brand/wordmark-1000.png)

# LocFinch

A self-hosted voice engine for a home assistant you can actually hear. Your microphone goes in, a
large language model thinks, and spoken audio comes back out — over WebRTC, in the browser, on your
own hardware. You choose every stage of that chain and nothing has to leave your network.

Current version **0.3.0**. The running app reports it at `GET /api/v1/version`, alongside the event
protocol version it speaks.

## The chain, and what you can plug into it

| Stage | What ships |
| --- | --- |
| **Brain** | Ollama (native, the default), Anthropic, or any OpenAI-compatible endpoint — which covers OpenAI, DeepSeek, Groq, Mistral, xAI, Together, OpenRouter, LM Studio, LocalAI, vLLM, llama.cpp's server and friends. A mock brain exists so the rest of the chain can be exercised on its own. |
| **Ears** | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) running locally (default, `base.en`), or an OpenAI-compatible `/audio/transcriptions` endpoint. |
| **Voice** | [Goldfinch](https://github.com/flockspeech/flockspeech) (default: 44 MB ONNX voices, CPU-only, understands `[laugh]`/`[sigh]`/`[breath]`), [Piper](https://github.com/OHF-Voice/piper1-gpl) over HTTP as the neutral fallback, a [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI) server on your network, or an OpenAI-compatible `/audio/speech` endpoint. A mock voice emits 220 Hz tones and says plainly that it is not speech. |
| **Detection** | [Silero VAD](backend/models/silero_vad.onnx) 6.3, vendored in this repository with its checksum. |

## What it does today

- **Hands-free calls in the browser.** One button opens a WebRTC session: the browser sends its
  microphone, the backend runs voice-activity detection, transcribes, sends the turn to the model,
  and speaks the reply back over the same connection. Barge-in stops playback and the in-flight
  reply promptly.
- **Two session types.** WebRTC for real conversations, and a text-only WebSocket session that needs
  no microphone, so any client can drive the same pipeline.
- **Profiles.** A profile is one complete wiring — model card, ears, voice, VAD settings, speaking
  style. Switch profiles without restarting anything.
- **Provider management in the UI.** A card per engine, connection tests that report what the engine
  actually answered, and one-click install cards that generate a compose overlay
  (`docker-compose.services.yml`) and bring the engine up for you.
- **Model memory.** The Memory page asks your LLM provider what it currently has resident, shows the
  answer in plain numbers, and has an **Unload** button that asks the provider to drop the model and
  free the VRAM. Those numbers come from the provider; this app never estimates them.
- **Speaking shaped to the wire.** Sentence-at-a-time streaming to the speaker, chunk-size dials,
  per-profile VAD cutoffs (start/end-of-speech thresholds, minimum utterance length), expressive
  markers where the engine honours them, and a Speech Laboratory page to hear the difference.
- **Call recording.** Each call keeps the microphone and the assistant as two WAV files in your data
  directory, with a retention cap you set in the UI (default 20 sessions).
- **Home Assistant.** A client that exposes light/switch/climate/media_player/scene/script tools to
  the model, with the token held only in the backend. It has been driven against a contract-faithful
  fake, **never against a real Home Assistant instance** — treat it as unverified until you try it.

## What it does not claim

- **No wake word and no speaker identification.** You press a button to start a call.
- **TURN (remote clients, strict NAT, VPN) is configured but untested.** LAN calls work with host and
  server-reflexive ICE candidates; `docker-compose.yml` carries a commented `turn` profile for anyone
  willing to be the first to try it.
- **Voice quality is whatever you choose.** The default Goldfinch voices are small, CPU-only and
  mid-quality; a Kokoro box sounds better and wants its own process or GPU. Each engine's real
  capability is labelled per feature, never smoothed over.
- **Listening is English-tuned by default** (`base.en`). A multilingual faster-whisper model works,
  but nothing here has been measured in another language.
- **Spoken output has only been verified as far as the wire.** The backend counts what it sent —
  bytes, seconds, drops, flushes — and the WebRTC page shows the counters, but no test has ever
  listened to a speaker. If something sounds wrong, the counters say where to look.
- **Sessions are in memory.** Restart the container and active calls drop; saved configuration,
  profiles and recordings do not.

## Requirements

- **Python 3.12** (the image uses 3.12.16), and **Node 22** only if you build the UI yourself.
- **CPU-only works.** The shipped defaults — faster-whisper `base.en` and Goldfinch — both run on
  CPU. On the maintainer's machine listening answered in roughly 0.8 s per utterance and speaking ran
  about 30× faster than real time. Those are one machine's numbers, not a promise: nothing in the app
  times speech for you.
- **A GPU matters only for a local LLM.** Every other stage, and every hosted provider, works without
  one. **No model weights are in this repository** — you pull them (Ollama, Hugging Face) or this app
  caches them on first use.
- **Docker** for the quick start below; not required otherwise.

## Quick start (Docker, recommended)

```bash
git clone https://github.com/LocSh/locfinch.git
cd locfinch
cp .env.example .env          # optional: the built-in defaults are usable as they are
docker compose up -d --build
```

Open **http://localhost:8000**. The image builds the UI in a Node stage and the backend serves it, so
there is nothing else to run. Your data — SQLite database, recordings, generated secret key, model and
voice caches — lives in the `locfinch-data` volume.

The compose file points Ollama at `host.docker.internal:11434`, which works out of the box on Docker
Desktop. **On Linux**, either add this to the `orchestrator` service or set the model card to your
Ollama machine's LAN address:

```yaml
    extra_hosts:
      - "host.docker.internal:host-gateway"
```

Two optional compose profiles, and one overlay that pins the default engines and caches their weights
in the volume:

```bash
docker compose --profile local-llm up -d    # run Ollama itself inside compose
docker compose --profile turn up -d         # coturn, for remote clients (untested)
docker compose -f docker-compose.yml -f docker-compose.audio.yml up -d --build
```

## Run it without Docker

Backend, from the repository root:

```bash
python -m venv backend/.venv
backend/.venv/Scripts/activate                 # Windows
# source backend/.venv/bin/activate            # Linux / macOS
pip install -r backend/requirements.txt
pip install -r backend/requirements-optional.txt   # the default listen/speak engines
uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Then either use the Vite dev server, which proxies `/api` and `/ws` to the backend:

```bash
cd frontend
npm install
npm run dev                # http://localhost:5173
```

or build once and let the backend serve the UI:

```bash
cd frontend && npm run build
cd .. && set LF_STATIC_DIR=frontend/dist       # export LF_STATIC_DIR=frontend/dist on Linux
uvicorn app.main:app --app-dir backend --port 8000
```

Interactive API docs live at `/docs`; the machine-readable surface is `GET /openapi.json`.

## First run

1. Open the app and go to **Providers**. Choose the model card — Ollama is the default and needs only
   a base URL and a model name — then confirm the listening and speaking cards. A card that cannot
   reach its engine says so, in words, with the error it received.
2. Go to **Voice** and pick the profile to use. Every dial prints the value that currently applies.
3. Press **Start call** and allow the microphone.

Browsers only grant a microphone on a secure context: `http://localhost` and `https://…` qualify, a
plain `http://192.168.x.x` address does not. To use the app from another device on your network, put
it behind HTTPS (a reverse proxy or a self-signed certificate) — the app does not terminate TLS
itself.

## Configuration

Every setting has a field in the UI and an `LF_*` environment variable of the same name in upper case.
`.env.example` lists them all; [`docs/CONFIG.md`](docs/CONFIG.md) explains what each one does. The ones
worth knowing first:

| Variable | Default | Meaning |
| --- | --- | --- |
| `LF_DATA_DIR` | `./data` | database, recordings, secret key, caches |
| `LF_ADMIN_TOKEN` | unset | **authentication stays off while this is unset** — the development posture, and the app logs a warning about it at startup |
| `LF_SECRET_KEY` | generated once | Fernet key that encrypts saved provider secrets at rest |
| `LF_OLLAMA_BASE_URL` | `http://localhost:11434` | where the default model card looks |
| `LF_STT_ENGINE` / `LF_TTS_ENGINE` | `faster_whisper` / `goldfinch` | the shipped defaults; set either one empty to run without that stage |
| `LF_CORS_ORIGINS` | `["http://localhost:5173"]` | what the Vite dev server needs |

Provider base URLs and API keys saved through the UI are encrypted with that Fernet key and are never
returned by an API route, written to a log, or sent to the browser. `data/`, `*.db`, `secret.key` and
`.env` are git-ignored — keep them that way.

## Where your data goes

Nothing phones home. The only outbound requests go to the engines you configure, plus Hugging Face for
Whisper and Piper weights the first time an engine needs them. There is no analytics, no crash
reporting, no update check. The database, call recordings, generated secret key and any downloaded
voice files stay inside your data directory, and the retention setting decides how many recordings
survive.

## Repository layout

```
backend/app/                FastAPI backend: orchestrator, session state, VAD, providers, WebRTC
backend/models/             the vendored Silero VAD model and its provenance
backend/requirements.txt    the core dependencies
backend/requirements-optional.txt
frontend/                   React + TypeScript + Tailwind UI (the logo art is in public/brand/)
docs/                       USER_GUIDE, API, CONFIG, EVENT_PROTOCOL, EXPRESSIVE_SPEECH
docker-compose.yml          the default single-container deployment
docker-compose.audio.yml    same engines, pinned, with the caches kept in the volume
Dockerfile                  multi-stage: Node builds the UI, Python serves it
.env.example                every setting, commented
```

## Documentation

- [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) — how to use each page, including what is missing.
- [`docs/CONFIG.md`](docs/CONFIG.md) — every setting, its default and its effect.
- [`docs/API.md`](docs/API.md) — the HTTP surface and what each route answers.
- [`docs/EVENT_PROTOCOL.md`](docs/EVENT_PROTOCOL.md) — the WebSocket event envelope, protocol version 1.
- [`docs/EXPRESSIVE_SPEECH.md`](docs/EXPRESSIVE_SPEECH.md) — the marker vocabulary and which engine
  honours which marker.

## Licence

[MIT](LICENSE). Engines you enable bring their own licences — notably the phonemizer / espeak-ng chain
behind the default Goldfinch voice is GPL-3.0 — and model weights carry their own terms. Check those
before you redistribute anything.
