# Configuration reference

Every setting is a field on `Settings` (`backend/app/config.py`, pydantic-settings)
and is read from the environment with the prefix **`LF_`** — the field name,
upper-cased: `data_dir` → `LF_DATA_DIR`, `session_disconnected_ttl_s` →
`LF_SESSION_DISCONNECTED_TTL_S`.

A `.env` file is also read — **relative to the process working directory**. The
documented dev invocation runs from the repo root (`uvicorn app.main:app --app-dir
backend`), so a `.env` at the repo root is picked up; Docker reads the repo-root
`.env` through `env_file`. Unknown keys are ignored.

Copy `.env.example` to `.env` to start; never commit `.env`.

**The names here come from the code.** Every setting in `backend/app/config.py` is listed, and
no `LF_*` name is documented that the code no longer has. If the two ever drift apart, this is where it shows.

## Core

| setting | default | what it does |
|---|---|---|
| `LF_APP_NAME` | `LocFinch` | Application title, shown on the generated API docs (`/docs`) and in OpenAPI. Change it if you rename the product. |
| `LF_DATA_DIR` | `./data` | Home for everything stateful: the SQLite database, the generated secret key, downloaded TTS voices, and per-session call recordings. Created at startup if missing. In Docker this is the `locfinch-data` volume. |
| `LF_DB_PATH` | *(unset)* → `LF_DATA_DIR/locfinch.db` | Explicit database file location. |
| `LF_SECRET_KEY` | *(unset)* | Fernet key for the secret store. If unset, one is generated **once** and kept in `LF_DATA_DIR/secret.key` (written atomically, best-effort 0600 — on Windows ACLs are inherited), so it survives restarts as long as that volume does. Set it explicitly if you want the key to survive a wiped volume. **Honest status: v1 has no user-supplied provider credential yet** — every endpoint comes from the environment, the `credentials` DB table is reserved and never written, so today the key exists at rest but encrypts nothing. What is verified: the key is stable across restarts, an explicit `LF_SECRET_KEY` wins over the file and never touches disk, and an edited/truncated `secret.key` makes the app refuse to start with an actionable message instead of a bare cryptography error. Never logged, never returned by any route. |
| `LF_ADMIN_TOKEN` | *(unset)* | The single bearer token authorising every `/api/v1` route (and the control-WS upgrade). **If unset, the whole admin API is unauthenticated** — the backend logs a warning and calls it dev mode, and `GET /api/v1/system` answers `auth: "dev"` (or `"token"` once set), so the state is visible, never a guess. **A token is not needed for a desk-only start**: unset is the deliberate choice while nothing but your own machine can reach the port. Set it the moment anything else can — another room's browser, a phone, a forwarded or public address. How to set it, before launching: print a fresh value (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), then either export it in the shell that starts the process (`LF_ADMIN_TOKEN=...`, which wins over a file and lasts until that shell closes) or put that one line in a `.env` **in the folder you launch from** (repo root for the `--app-dir backend` invocation, `backend/.env` if you launch from inside `backend`; `.env.example` at the root is the template you copy, never read itself). The token then has to be sent from the browser once — `localStorage.setItem('vf_admin_token', '<token>')` in the console, then reload — and every request the UI makes carries it. A wrong or missing token is refused with 401. Changing it needs a restart. Never logged, never echoed back by a read route, and the status route says only `"token"` or `"dev"`. |
| `LF_LOG_LEVEL` | `INFO` | Python log level for the backend process. |

## Browser / serving

| setting | default | what it does |
|---|---|---|
| `LF_CORS_ORIGINS` | `["http://localhost:5173"]` | JSON list of browser origins allowed to call the API. Add your own (e.g. `["http://localhost:8000","http://127.0.0.1:8000"]`) when serving the built frontend from the backend. The WebRTC mic and control socket are same-origin requests from the app; this governs cross-origin API fetches. |
| `LF_STATIC_DIR` | *(unset)* | If set to a directory that exists (e.g. the built `frontend/dist`), it is served at `/` so backend and app share one origin. Unset = the app is served by the Vite dev server separately. |
| `LF_ICE_TURN_URL` | *(unset)* | Optional TURN server URL added to the ICE server list. Only needed for remote / strict-NAT / VPN clients; LAN access works with `host` + `srflx` candidates. **Not tested** — no TURN server has been exercised. |
| `LF_ICE_TURN_USER` | *(unset)* | TURN username. |
| `LF_ICE_TURN_PASS` | *(unset)* | TURN credential. |

## Session lifecycle

| setting | default | what it does |
|---|---|---|
| `LF_SESSION_DISCONNECTED_TTL_S` | `60` | How long an **abandoned** session may stay before it is torn down automatically (ADR-023). Abandoned means: it had a live control socket that went away and never came back, or the client died between creating the session and opening the socket. Teardown is the same path as pressing hang up — WebRTC closed, any live assistant turn cancelled, an in-progress call recording finalized to WAV files, session closed (later `GET` → 404). `0` disables the sweep. The sweep runs every 5 s. A session that is merely quiet but still connected is never touched, so a silent live call is safe. What the process actually chose is reported by `GET /api/v1/system` (`session_reaper: {on, ttl_s, sweep_s}`) and shown on the Diagnostics page — derived from the running app state, never a copied constant. |
| `LF_RECORDING_MAX_SESSIONS` | `20` | Recording retention (ADR-059, the maintainer's pick 2026-12-13): **how many sessions keep their two WAVs.** The newest N session folders under `LF_DATA_DIR/recordings/` stay; older **finished** sessions are swept — at start-up and every time a recorder stops (session close, the reaper's teardown, `POST /webrtc/recording {on:false}`) — so the cap holds the moment a call ends, not only after a restart. Only the WAVs are removed: the session row survives in the history list, which is honest because this product never stored the spoken words (ADR-018), so a swept session still shows on the Conversations page with no recordings. `0` = keep every session's audio and let the Audio page's delete be the only way out. A session whose recorder is still running is never swept — the same rail `DELETE /webrtc/recordings/{sid}` answers 409 on (ADR-020). Bytes and calendar age are deliberately **not** the knob: a byte quota can split a long call in half and an age limit keeps or drops by the calendar rather than by what the Conversations page counts; neither is implemented and neither is claimed. What the process chose is reported by `GET /api/v1/system` (`recording_retention: {on, max_sessions}`), printed by `GET /webrtc/recordings` next to the disk list (`retention: {max_sessions, policy, swept_at}`), and shown on the Diagnostics, Audio and General pages. |

## Models (LLM / STT / TTS)

| setting | default | what it does |
|---|---|---|
| `LF_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama endpoint probed by the providers layer. Works with a remote Ollama (compose profile `local-llm` runs one locally if you prefer). |
| `LF_LLM_MODEL` | *(empty = whatever the provider lists first)* | The model used when a **profile names none**. Set it and the guess goes away — Ollama lists models by `modified_at`, so an unset default silently follows whichever model was touched last (this machine lists `gemma4:12b` first today, which is coincidence, not a setting). A profile that names its own model still wins; the default is read per turn, so changing it needs no session restart, and it is reported by `GET /api/v1/system` as `llm_default_model`. A name that does not exist is **not** quietly replaced — the turn fails with an honest error event naming it. |
| `LF_STT_ENGINE` | `faster_whisper` — **shipped default** (ADR-058, 2026-12-13) | Speech-to-text. `mock` = deterministic test engine; `faster_whisper` = installed and live-verified. Anything else logs an error and STT stays off. **Always segment/batch mode**: a transcript is published after an utterance ends; this is never streaming and is labelled `mode:"segment"` on every event. The default was set 2026-12-13 from measurements taken on the maintainer's machine (~0.8 s transcript latency); set it **empty** to run with no listening at all. |
| `LF_STT_MODEL` | *(empty)* → `base.en` | Engine model id (`faster_whisper` falls back to `base.en`). Weights come from Hugging Face on the first call that needs them — nothing is pre-downloaded at start-up. |
| `LF_TTS_ENGINE` | `goldfinch` — **shipped default** (ADR-058 + ADR-037's measured recommendation) | Assistant speech downlink. `mock` = 220 Hz tones per sentence, a plumbing check explicitly **not speech**; `piper` = local speech, the **neutral fallback** (built and live-verified; its voice downloads once into `LF_TTS_VOICE_DIR`); `kokoro` = a Kokoro-FastAPI server on the network (built and live-verified against a Kokoro box on the maintainer's network: one WAV request per sentence, 0.39 s for a short sentence, 0.64 s for three); `goldfinch` = flockspeech Goldfinch/Junco — tiny expressive voices (44 MB ONNX, **CPU-only**, no GPU used or needed; native `[laugh]`/`[sigh]`/`[breath]` tags; the voices ship inside the wheel, so there is no download step; measured on the maintainer's machine: warm first-chunk median 26 ms for an ack, RTF ≈ 0.03). Set it **empty** and the assistant answers as text and stays silent. |
| `LF_TTS_VOICE` | *(empty = the engine's own default)* | Piper: a voice name (downloaded once into `LF_TTS_VOICE_DIR`; `en_US-lessac-medium` is what Piper itself defaults to). Kokoro: a voice id from the server's own list (72 of them live, e.g. `af_bella`); empty asks the server for its `default_voice`. Goldfinch: `goldfinch` (relaxed, expressive) or `junco` (neutral reading voice). |
| `LF_TTS_VOICE_DIR` | *(empty)* → `LF_DATA_DIR/tts-voices` | Where Piper voice weights are cached. A provider card that leaves its **Voice folder** field blank gets this same folder, so a weight Piper fetches on first speech lands on the data volume and survives a rebuilt image; the folder is also what `GET /api/v1/providers/presets` reports as `tts.piper.voice_dir` (ADR-065). |
| `LF_TTS_BASE_URL` | *(empty)* | The Kokoro server address, e.g. `http://YOUR-KOKORO-BOX:8880`. Required for `LF_TTS_ENGINE=kokoro`; without it the engine refuses to build and TTS stays off. |
| `LF_TTS_MODEL` | *(empty)* → `kokoro` | The Kokoro server's model id (the box also serves `tts-1`, `tts-1-hd`, `gpt-4o-mini-tts`). |
| `LF_SPEECH_STYLE` | `natural` | Speech-direction preset (ADR-036): `natural` (light spoken style), `expressive` (the model may steer with `{laugh}` `{e:…}` `{d:…}` `{p:…}` markers, rendered natively only when the TTS engine advertises it — otherwise honest approximations), `professional` (no markers, plain prose), `custom` (flags from `LF_SPEECH_CUSTOM`). The preset only changes what the LLM is instructed to emit and how the Expressive Speech Engine renders it; markers never reach transcripts or captions. See docs/EXPRESSIVE_SPEECH.md. |
| `LF_SPEECH_CUSTOM` | *(empty)* | JSON flags used when `LF_SPEECH_STYLE=custom`, e.g. `{"vocal":"yes","fillers":true,"emotion":true,"delivery":true,"pause":"all"}`. Keys not given keep the defaults; malformed JSON falls back to defaults (logged). |
| `LF_SPEECH_CHUNK_MAX_CHARS` | `240` | Speech chunking (ADR-039): character budget for one synthesis call. The **first chunk of a reply is always the first sentence alone** (first-audio latency stays sentence-level); after that, consecutive sentences **already waiting** in the pipeline are coalesced into one call, joined with a single space — the coalescer never waits for text that has not arrived. Merged text never exceeds this budget; `0` disables merging (old one-sentence-per-call behaviour). What grows with a bigger budget is only *wasted computation after an interruption* (bounded by the budget); audible stop stays instant — the playback buffer is cleared within one frame (docs/EXPRESSIVE_SPEECH.md has the interruption analysis). |
| `LF_SPEECH_CHUNK_MIN_CHARS` | `60` | Short-clause fold threshold: a chunk still below MIN keeps merging with the next queued sentence, and a short next sentence (below MIN) is folded even when the chunk is already at or above MIN — short clauses therefore never get their own staccato call. Two sentences that are **both** ≥ MIN keep their own boundary (their punctuation carries the beat; no fake silence is inserted). Clamped to `LF_SPEECH_CHUNK_MAX_CHARS`; larger-than-MAX sentences stand alone. |

## Home Assistant

| setting | default | what it does |
|---|---|---|
| `LF_HA_URL` | *(empty = off)* | Home Assistant base URL. Empty disables the integration entirely. |
| `LF_HA_TOKEN` | *(empty)* | HA long-lived access token. Stays in the backend: never returned by any route, never written to a log, never sent to the browser. |
| `LF_HA_ALLOWED_DOMAINS` | `["light","switch","climate","media_player","scene","script"]` | JSON list of HA **domains** whose services may be called — both by the admin HA page and by the assistant's tool loop. A safety rail, not a sandbox. Per-profile `allowed_entities` narrows this further (ADR-021); per-profile `confirm_entities` adds an approval step (ADR-022). Neither ever widens access. |

## Not set by environment

Some behaviour is deliberately not an env knob, so nobody mistakes it for
configurable: interruption mode, VAD numbers, HA entity allowlists and approval
lists are **profile** settings (snapshotted when a session starts); per-session
`ws_token` values are generated; model pulls need an explicit confirm in the UI.

### faster-whisper decoding defaults (provider instance settings, not env knobs)

The `faster_whisper` STT adapter ships tightened decoding defaults plus a
transcript guard, because Whisper with library defaults hallucinates speech
that was never said on noise-only or faint segments (the maintainer's report:
"Okay. Okay. All right. … Bye. Bye. Bye…"). These are constructor defaults on
the provider instance (`backend/app/providers/stt/faster_whisper.py`, ADR-038),
not `LF_*` settings — there is no fake control here, and an older installed
faster-whisper that rejects one of the options falls back to library defaults
(the fallback is logged, and the guard still filters the result):

| knob | shipped default | what it does |
|---|---|---|
| `vad_filter` | `True` | faster-whisper's own per-segment VAD inside the decoder, on top of ours. |
| `condition_on_previous_text` | `False` | A made-up sentence no longer seeds the prompt for the next window — the single biggest cause of the hallucination cascade. |
| `no_speech_threshold` | `0.6` | Segments the decoder itself scores as "not speech" produce no output. |
| `log_prob_threshold` | `-0.6` | Stricter than the library default: low-confidence decoding is abandoned instead of guessed. |
| `compression_ratio_threshold` | `2.4` | Text that compresses too well (word loops) is rejected — this is what kills the "Bye bye bye" repetition. |
| `beam_size` | `2` | Beam search width. |
| `temperature` | `(0.0, 0.2)` | Sampling temperature fallback tuple. |
| `min_segment_duration_s` | `0.30` | Audio shorter than this is not a word: skipped before decoding. |

Five of those are also **provider-configuration fields** (ADR-041): a speech-to-text card on the
AI Providers page can carry `vad_filter`, `no_speech_threshold`, `log_prob_threshold`, `beam_size`
and `min_segment_duration_s`, each validated to the range above, and the provider instance the app
builds really receives them. They are still not environment settings — no `LF_*` name exists for
them — and a card that leaves one blank keeps the shipped default. `condition_on_previous_text`,
`compression_ratio_threshold` and `temperature` stay code-only: no control is offered for them.

### goldfinch render dials (provider instance settings, not env knobs)

The `goldfinch` TTS adapter ships nothing of its own: the pacing knobs are the
installed engine's — `Voice.stream(text, speed=1.0, steps=None, seed=0,
pause=0.25)`, measured on this box from the wheel's own signature and docstring
("generation steps (default 8; 4 is faster, a little rougher)", "seed fixes the
random voice variation", "a short pause after each but the last"). Like the
Whisper dials above, these are **provider-configuration fields** (ADR-042): a
text-to-speech card on the AI Providers page can carry `speed` (0.25–4), `steps`
(1–50), `seed` (0–2147483647) and `pause` (0–1 seconds), each validated to that
range and really passed to the instance the live pipeline speaks through, so a
conversation's spoken turns land at the pacing the card stores. They are not
environment settings — no name exists for them — and a card that leaves one
blank keeps the engine's own value. Engines whose spec does not list a knob
cannot store it at all, so no card shows a control that would do nothing.

On top of the decoder, a pure guard (`accept_segment`) drops segments whose
`no_speech_prob` exceeds the threshold, whose `avg_logprob` is below it, whose
`compression_ratio` exceeds it, that repeat the previously accepted segment,
or that contain a repeated cycle of ≤3 words 3+ times. Every drop is logged at
INFO with its reason and counted on the instance (`rejected_segments`, shown in
the connection-test detail) — so diagnostics state how much was filtered. When
everything is rejected the transcript is `""`: the pipeline treats that as no
speech, and no empty user turn is created (the STT worker drops empty
transcripts).
`LF_HA_URL`-adjacent fields `home_assistant.url` / `enabled` on a profile exist
in the profile shape but are **not wired** — there is one HA connection per
backend, and we do not present unimplemented controls.
