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

**This file is a tested contract.** A guard in the maintainer's development record
(`backend/tests/test_config_docs.py`, not published here) fails if a
setting exists in the code but is missing here, or if this file (or `.env.example`)
mentions a `LF_*` name that no longer exists in the code. Config drift is a test
failure, not a documentation surprise.

## Core

| setting | default | what it does |
|---|---|---|
| `LF_APP_NAME` | `LocFinch` | Application title, shown on the generated API docs (`/docs`) and in OpenAPI. Change it if you rename the product. |
| `LF_DATA_DIR` | `./data` | Home for everything stateful: the SQLite database, the generated secret key, the generated admin token (`admin_token`, see `LF_ADMIN_TOKEN`), downloaded TTS voices, and per-session call recordings. Created at startup if missing. In Docker this is the `locfinch-data` volume. |
| `LF_DB_PATH` | *(unset)* → `LF_DATA_DIR/locfinch.db` | Explicit database file location. |
| `LF_SECRET_KEY` | *(unset)* | Fernet key for the secret store. If unset, one is generated **once** and kept in `LF_DATA_DIR/secret.key` (written atomically, best-effort 0600 — on Windows ACLs are inherited), so it survives restarts as long as that volume does. Set it explicitly if you want the key to survive a wiped volume. **Honest status: v1 has no user-supplied provider credential yet** — every endpoint comes from the environment, the `credentials` DB table is reserved and never written, so today the key exists at rest but encrypts nothing. What is verified: the key is stable across restarts, an explicit `LF_SECRET_KEY` wins over the file and never touches disk, and an edited/truncated `secret.key` makes the app refuse to start with an actionable message instead of a bare cryptography error. Never logged, never returned by any route. |
| `LF_ADMIN_TOKEN` | *(unset)* | The single bearer token authorising every `/api/v1` admin route. **Unset no longer means unauthenticated** (ADR-070): at start-up the app resolves the token in this order — `LF_ADMIN_TOKEN`, then the file `admin_token` inside `LF_DATA_DIR`, then a freshly generated 32-byte token written to that file and reused by every later start, so browsers keep working after a restart. The generated value is never printed to the log and never returned by a route; read it deliberately with `python -m app.admin_token --show`, replace it with `--rotate` (in Docker: `docker compose exec orchestrator python -m app.admin_token --show`). `GET /api/v1/system` answers `auth: "token"` plus `auth_source: "env"` / `"file"` / `"generated"`, so both the posture and where the token came from are visible, never a guess. To use your own value: print one (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), then either export it in the shell that starts the process (it wins, and no file is written for you) or put that one line in a `.env` **in the folder you launch from** (repo root for the `--app-dir backend` invocation, `backend/.env` if you launch from inside `backend`; `.env.example` at the root is the template you copy, never read itself). The token then has to be sent from the browser once — paste it into the unlock card on the home page, or `localStorage.setItem('vf_admin_token', '<token>')` in the console and reload — and every request the UI makes carries it. A wrong or missing token is refused with 401. Changing it needs a restart and a fresh paste. A too-short explicit token is called out in the log rather than shipped quietly. Never logged, never echoed back by a read route. This token does **not** authorise the control WebSocket: that socket opens on a single-use pass from `POST /api/v1/sessions/{id}/ws-ticket` (ADR-071, see `LF_WS_ALLOW_SESSION_TOKEN` below) — details in `SECURITY.md` at the repository root. |
| `LF_WS_ALLOW_SESSION_TOKEN` | `false` | Escape hatch for the pre-ADR-071 control-socket address. By default `/ws/control` is opened with a pass from `POST /api/v1/sessions/{id}/ws-ticket`: valid 30 s, spent the moment it is consumed, dropped when the session closes, and tied to the session it was minted for — so what a proxy log or a browser history keeps is already dead when anyone reads it back. `true` re-accepts `?session_id=..&token=<ws_token>`, which puts a secret that lives as long as the session into a URL, and returns `ws_token` in the session-create response again; each connect on that path logs that it happened. Only turn it on for a client that cannot call the mint endpoint, and expect to have to explain why. |
| `LF_ALLOW_UNAUTHENTICATED` | `false` | `true` runs with no admin token at all — the only way to get the posture this project shipped before ADR-070. Every admin route then answers without credentials: the log says so once per process and reports a count afterwards, and `GET /api/v1/system` answers `auth: "dev"`, `auth_source: "none"`. Meant for a development machine on a network you control; `docker-compose.yml` publishes port 8000 on every interface, so on a shared LAN this hands the whole box (providers, history, Home Assistant calls) to anything that can reach the port. No token file is created for such a box. |
| `LF_LOG_LEVEL` | `INFO` | Python log level for the backend process. |

## Browser / serving

| setting | default | what it does |
|---|---|---|
| `LF_CORS_ORIGINS` | `["http://localhost:5173"]` | JSON list of browser origins allowed to call the API. Add your own (e.g. `["http://localhost:8000","http://127.0.0.1:8000"]`) when serving the built frontend from the backend. The WebRTC mic and control socket are same-origin requests from the app; this governs cross-origin API fetches. The control socket also checks `Origin` on the handshake: it accepts an origin equal to the address the handshake arrived at (which is how a phone or laptop elsewhere on the LAN gets in without listing every device here) or one listed here; `["*"]` allows every origin, and a client that sends no `Origin` at all (not a browser) is let through. |
| `LF_STATIC_DIR` | *(unset)* | If set to a directory that exists (e.g. the built `frontend/dist`), it is served at `/` so backend and app share one origin. Unset = the app is served by the Vite dev server separately. |
| `LF_ICE_TURN_URL` | *(unset)* | Optional TURN server URL added to the ICE server list. Only needed for remote / strict-NAT / VPN clients; LAN access works with `host` + `srflx` candidates. **Untested here** — no TURN server has been exercised (see the maintainer's known-issues list). |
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
| `LF_STT_ENGINE` | `faster_whisper` — **shipped default** (ADR-058, 2026-12-13) | Speech-to-text. `mock` = deterministic test engine; `faster_whisper` = installed and live-verified. Anything else logs an error and STT stays off. **Always segment/batch mode**: a transcript is published after an utterance ends; this is never streaming and is labelled `mode:"segment"` on every event. The default is the maintainer's pick, recorded 2026-12-13 (measured in docs/STT_EVALUATION.md: 0.17–0.31 s of decoding per segment, barely affected by how long the segment was, on top of the end-of-speech tail — 500 ms at the shipped default; what used to make the *first* segment of a session slower was the engine loading its model inside that first call (0.33–0.70 s on the live box), not decoding; ADR-090 moved the load to session setup, and the load itself logs one line so it is no longer invisible); set it **empty** to run with no listening at all. |
| `LF_STT_MODEL` | *(empty)* → `base.en` | Engine model id (`faster_whisper` falls back to `base.en`). Weights come from Hugging Face on the first call that needs them — nothing is pre-downloaded at start-up. |
| `LF_TTS_ENGINE` | `goldfinch` — **shipped default** (ADR-058 + ADR-037's measured recommendation) | Assistant speech downlink. `mock` = 220 Hz tones per sentence, a plumbing check explicitly **not speech**; `piper` = local speech, the **neutral fallback** (built and live-verified; its voice downloads once into `LF_TTS_VOICE_DIR`); `kokoro` = a Kokoro-FastAPI server on the network (built and live-verified against the maintainer's box: one WAV request per sentence, 0.39 s for a short sentence, 0.64 s for three); `goldfinch` = flockspeech Goldfinch/Junco — tiny expressive voices (44 MB ONNX, **CPU-only**, no GPU used or needed; native `[laugh]`/`[sigh]`/`[breath]` tags; the voices ship inside the wheel, so there is no download step; measured on this box: warm first-chunk median 26 ms for an ack, RTF ≈ 0.03 — see docs/TTS_BENCHMARKS.md). Set it **empty** and the assistant answers as text and stays silent. |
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
| `LF_HA_URL` | *(empty = off)* | Home Assistant base URL. Empty disables the integration entirely — unless an address has been saved in the app, which wins over this row (see below). |
| `LF_HA_TOKEN` | *(empty)* | HA long-lived access token. Stays in the backend: never returned by any route, never written to a log, never sent to the browser. A token saved on the **Home & devices** page is stored encrypted there and wins over this one. |
| `LF_HA_ALLOWED_DOMAINS` | `["light","switch","climate","media_player","scene","script"]` | JSON list of HA **domains** whose services may be called — both by the admin HA page and by the assistant's tool loop. A safety rail, not a sandbox. The same list is editable on the **Home & devices** page, and while a list is saved there this row does not apply. Per-profile `allowed_entities` narrows this further (ADR-021); per-profile `confirm_entities` adds an approval step (ADR-022). Neither ever widens access. |

Two things about these names were got wrong on a real box (2026-12-17), so they are
worth saying plainly. `LF_HA_URL` is the switch: a token with no URL leaves Home
Assistant entirely off, and the backend now logs that at startup instead of failing
quietly. And an HA address typed into `LF_OLLAMA_BASE_URL` is not the same setting
misspelled — it points the **LLM** at Home Assistant, which breaks the model *and*
leaves Home Assistant unconfigured at the same time. `LF_HA_TOKEN` belongs in the
gitignored `.env`, never in `docker-compose.yml`: the compose file ships with the
project, and a committed HA token is a credential you then have to revoke.

The same three values can also be set inside the app (ADR-094). The
**Home & devices** page (`/integrations`) has an address box, a token box and the
domain checkboxes; saving there takes effect immediately — the running backend swaps
its Home Assistant client, so there is no container restart and no rebuild. A saved
value wins **field by field**, which is the useful part: `.env` can hold the token
while the page holds a corrected address. Every screen and every API response names
which source is in force (`set on this page`, `set in .env`, or `not set`), so a
value that is *not* being used is visible as such instead of being a mystery.
Removing the saved values on that page hands control back to the three settings in
the table above, and an
unusable saved value — an address that fails validation, a token that cannot be
decrypted, a malformed domain list — falls back to the environment **with a log line
naming the reason**, because a silent fallback is how a wrong variable can sit there
for a whole session unnoticed.

The saved row lives in the SQLite file on the data volume (`app_settings`, key
`home_assistant`) with the token Fernet-encrypted by the same key as provider
credentials (`LF_SECRET_KEY` or `data_dir/secret.key`), so it survives an image
rebuild and is lost with the volume. The token is **write-only** in the interface:
the page reports its length and where it came from and can replace it, but nothing
in the app will ever display it.

## Not set by environment

Some behaviour is deliberately not an env knob, so nobody mistakes it for
configurable: interruption mode, VAD numbers, HA entity allowlists and approval
lists are **profile** settings (snapshotted when a session starts); control-socket passes are
minted per connect and expire on their own (ADR-071); model pulls need an explicit confirm in the UI.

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
`home_assistant.url` / `enabled` **on a profile** exist in the profile shape but are
**not wired** — there is one Home Assistant connection per backend, set on the
**Home & devices** page or through `LF_HA_URL` / `LF_HA_TOKEN` /
`LF_HA_ALLOWED_DOMAINS` above, and we do not present
unimplemented controls.
