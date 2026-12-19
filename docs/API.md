# HTTP + WS API (v0 — current surface)

Base: `http://127.0.0.1:8000`. JSON everywhere. Interactive docs: `/docs` (FastAPI).

**This file is a tested contract:** a guard in the maintainer's development record
(`backend/tests/test_api_docs.py`, which is not published here) compares the routes the app
actually exposes (from its OpenAPI spec) with the `METHOD /path` entries written here — a route with
no entry here fails, and an entry the app no longer has fails too. Keep entries as a backticked HTTP method followed by the path so the guard can
read them.

**Auth:** every `/api/v1/*` route except `/healthz` and `/version` requires
`Authorization: Bearer <admin token>` (ADR-070). That token is `LF_ADMIN_TOKEN` when the operator set
one, and a token the server generated into its data directory on first run when they did not — read it
back with `python -m app.admin_token --show`. A server that has no token answers admin routes with 503
instead of serving them; only `LF_ALLOW_UNAUTHENTICATED=true` opts out, and it says so in the log and
in `GET /api/v1/system`. The control WebSocket does **not** use this bearer token — it opens on a
single-use pass from `POST /sessions/{id}/ws-ticket` (ADR-071, see *WebSocket* below).

## Health
- `GET /api/v1/healthz` — `{status:"ok"}` (public)
- `GET /api/v1/version` — app version + protocol (public)

## Profiles (`/api/v1/profiles`)
- `GET /profiles` · `GET /profiles/active` · `GET /profiles/{id}`
- `POST /profiles` (create) · `PUT /profiles/{id}` (full replace, optimistic version check)
- `DELETE /profiles/{id}` · `POST /profiles/{id}/duplicate` · `POST /profiles/{id}/activate`
  - Delete refuses with **409** when the profile has session history (FK); pass
    `?purge_sessions=true` to delete the session rows too (explicit, never implicit).
- Profile `interruption` block: `{mode: "disabled"|"smart"|"aggressive" (default smart),
  smart_speech_ms: 0–3000 (default 400)}`. Snapshot onto each session at creation:
  *disabled* never barges in; *smart* interrupts only if VAD speech is still in the same
  segment after `smart_speech_ms` of sustained speech; *aggressive* interrupts at
  `speech_start`. Editing the profile affects **new** sessions only.
- Profile `vad` block (per-profile VAD overrides, ADR-019): all five keys optional —
  `{start_threshold?, end_threshold? (both 0.05–0.95), min_silence_ms? (100–3000),
  max_speech_s? (5–120), pad_ms? (0–500)}`; `null`/absent = the global setting from
  `PUT /system/vad`. `end_threshold >= start_threshold` **within the profile** → 422;
  a mix of override + global that breaks hysteresis is clamped (end = start−0.05) at
  offer time **with a warning log**. Snapshot onto each session at creation — profile
  edits affect **new** sessions only (global changes still apply to new offers).
  Legacy pre-2026-12 vad blocks (model/threshold/min_speech_ms…) are dropped on read.

## Providers (`/api/v1/providers`)
- `GET /providers` — registered providers
- `POST /providers/llm/{pid}/test` — connectivity probe
- `GET /providers/llm/{pid}/models` — list from Ollama (tags, sizes)
- `GET /providers/llm/{pid}/model?name=` — real capabilities from `/api/show`
- `POST /providers/ollama/pull` — **requires `{"confirm": true}`** (202; never implicit)
- `GET /providers/ollama/pulls` — progress of active/recent pulls
- `GET /providers/discover` — parallel read-only auto-scan of local services (short timeouts). Rows: `{kind, id, base_url/port, detected, detail, latency_ms, how}`; detected rows name the route that answered (Ollama rows also carry the live model list). Not-detected rows carry a `get_tool` panel (pip command, docker compose block, upstream links). Never mutates settings or providers.
- `GET /providers/presets` — curated voice presets: Kokoro ids with plain-language descriptions, Piper weights actually present on disk plus `tts.piper.voice_dir`, the folder that holds them and the folder a documented-but-missing weight downloads into on first speech (ADR-065), Goldfinch/Junco (expressive flag marks native sound-tag capability)

## Sessions & turns (`/api/v1`)
- `POST /sessions` `{profile_id?, voice?}` → `{session_id, profile_id, status, interruption_mode, smart_speech_ms, vad_override, ha_allowed_entities, ha_confirm_entities, voice}` (201).
  No socket credential in the body: `ws_token` is only returned when `LF_WS_ALLOW_SESSION_TOKEN=true` re-enables the legacy address form (ADR-071).
- `POST /sessions/{id}/ws-ticket` → `{session_id, ticket, expires_in_s}` (200) — one single-use pass for one control-socket connect: 30 s, spent on the way in, dropped when the session closes. Unknown/closed session → 404; 100 unused passes outstanding → 429. See *WebSocket* below and ADR-071.
- `GET /sessions/{id}` → `{…, status, generation, interruption_mode, smart_speech_ms, vad_override, ha_allowed_entities, ha_confirm_entities, pending_confirms, speak, voice}`
- `GET /sessions` → `{"sessions": [{"session_id", "profile_id", "status", "live", "created_at", "updated_at", "recordings": [names]}], "total"}` — history newest first.
  Recordings are listed by file name only: transcripts are streaming events and are
  never stored, so no conversation text is implied here (the Conversations page says so).
  - `ha_allowed_entities` is the profile's `home_assistant.allowed_entities` snapshotted at creation: exact entity_ids, domains or `domain.*` globs the assistant may *act on*, on top of the global domain allowlist (empty = unrestricted within those domains; a profile can only narrow, never widen). Targetless service calls are refused while non-empty; reads stay open. See ADR-021.
  - `ha_confirm_entities` is the profile's `home_assistant.confirm_entities` snapshotted at creation: entities whose service calls are parked for user approval instead of running (same pattern syntax). See ADR-022.
  - `pending_confirms` is the live list `[{confirm_id, name, args, action, fingerprint, turn_id, expires_in_s}]` of actions awaiting approval (max 3, lazy 120 s expiry). `action` is a plain-language rendering of the **normalized** action — the one approval will run — and `fingerprint` is what that approval is bound to (ADR-069).
- `POST /sessions/{id}/confirm` `{confirm_id, approve: true|false}` → `{approved, executed, ok?, result}` — approve or deny a parked action. Approval runs the **stored** action, after re-checking it against the permissions in force at approval time (global domains + this profile's `ha_allowed_entities`), and refuses if its fingerprint no longer matches the one shown — so an approval cannot be about entity A and execute against entity B, and an allowlist tightened while the card was open still applies (ADR-069). The entry is consumed by the read, so a replayed approval gets 404 and nothing runs twice. Unknown/already-resolved/expired id → 404. Emits `tool.confirm.resolved`. See ADR-022.
- `POST /sessions/{id}/close` — tears down WebRTC + turn + marks closed
- `POST /sessions/{id}/turns` `{"text": "…"}` (1–4000 chars) → 202 `{turn_id, generation_id}`
  (one live turn per session; starting one while another runs interrupts the old one)
- `POST /sessions/{id}/interrupt` → `{generation_id}`
- `POST /sessions/{id}/speak` `{"enabled": true|false}` → `{speak}` — per-session assistant
  voice-reply toggle (in-memory, default on); affects the TTS downlink only.
- `POST /sessions/{id}/voice` `{"voice": "name"}` → `{voice}` — the voice THIS conversation answers in
  (ADR-064). `""` returns it to whatever the configured engine was built with; in-memory, like `speak`.
  The downlink reads it **per sentence**, so a change lands on what is spoken next and never on audio
  already playing. The name is not matched against a list here: pages ask the engine which names exist
  (below), and an engine that cannot enumerate them may still be named — the same rule provider cards
  follow. Unknown/closed session → 404; a name over 120 chars → 422.

## WebRTC (`/api/v1/webrtc`) — mic uplink + assistant downlink
- `POST /webrtc/offer` `{"session_id", "sdp"}` → `{"sdp"}` (answer). Single offer/answer
  round; client must send a fully gathered offer (no trickle ICE yet). The offer should
  contain two audio m-lines: mic (sendrecv) and downlink (recvonly). The server answers
  with a sendonly assistant-audio track — silent until a TTS engine writes PCM.
- `GET /webrtc/stats/{session_id}` → `{audio_frames_in, pcm_bytes_16k_mono_in, vad_speech_segments, audio_frames_out, audio_frames_out_silent, out_buffered_seconds, out_dropped_seconds, out_flushed_seconds}` (404 after close).
  `out_dropped_seconds` counts assistant audio the downlink ceiling threw away — **0.00 is the
  expected value** (ADR-066: the synthesizer waits for the listener instead of overwriting it),
  and a non-zero figure says exactly how much spoken audio never arrived. `out_flushed_seconds`
  counts audio the listener interrupted away, kept apart because a barge-in is not a loss.
- `POST /webrtc/recording` `{"session_id", "on"}` → `{"recording": bool, "dir"?, "files"?, "note"?}`.
  Toggles server-side recording of a **live** WebRTC session (409 "connect audio first" if
  there is none). Writes two honest 16 kHz mono WAVs under `LF_DATA_DIR/recordings/<sid>/`:
  `mic.wav` (exactly the PCM the VAD/STT receive) and `assistant.wav` (every downlink frame
  emitted, silence included). Deliberately no mixed file — the two directions share no
  sample-accurate clock. Files survive stop, hangup and restart of the call; removal is
  either explicit (DELETE below) or the shipped retention policy — ADR-059 (2026-12-13) keeps
  the audio of the newest `LF_RECORDING_MAX_SESSIONS` sessions and sweeps older finished ones
  at start-up and whenever a recorder stops. A session whose recorder is still running is never
  swept (the same rail DELETE answers 409 on).
- `GET /webrtc/recordings` → `{"recordings": [{"session_id", "files": [{"name","bytes"}], "bytes", "mtime", "active"}], "total_bytes", "retention": {"max_sessions", "policy", "swept_at"}}` — every recording on disk, newest first, with the cap that owns them next to the list (ADR-020, ADR-059).
- `GET /webrtc/recordings/{session_id}` → `{"files": [{"name", "bytes"}], "active": bool}`
- `DELETE /webrtc/recordings/{session_id}` → `{"deleted": "<sid>"}` — removes the whole
  folder; 409 "stop it before deleting" while a recorder is running for that session, 404
  if there is nothing to delete, traversal-style ids rejected (422, or 405 at the router).
- `GET /webrtc/recordings/{session_id}/{name}` → WAV download (`name` must be `mic.wav`
  or `assistant.wav`; anything else or a malformed session id → 422/404).

## System (`/api/v1/system`)
- `GET /system` → non-secret status: `version`, `event_protocol`, `auth` (`token`|`dev`),
  `turn_configured`, `ollama_base_url`, `vad_model`, current `vad` settings, `vad_limits`
  (min/max per knob) and `vad_defaults`. Never includes tokens or key material.
- `PUT /system/vad` partial `{start_threshold?, end_threshold?, min_silence_ms?,
  max_speech_s?, pad_ms?}` → merged settings. 422 on out-of-range values or when
  `end_threshold >= start_threshold` (hysteresis). Persisted in the `app_settings` DB
  table; applied to **new** WebRTC offers — running VAD tasks keep their start-time settings.
- `GET /system/llm-loaded` → `{providers: [{config_id, provider, can_unload, models:
  [{name, vram_bytes, size_bytes, expires_at}], vram_bytes, note?}, error?]}` — one row per
  registered provider configuration, as that provider reports it (ADR-067). Every byte figure is
  the provider's own (`/api/ps` for Ollama); nothing is estimated from a model name. A provider
  that hosts its weights elsewhere gets `can_unload: false` and a `note` saying so, never an
  empty list that would read as a measurement. A provider that is configured but unreachable gets
  `error` naming the failure, with no zero pretending the model is already gone.
- `POST /system/llm-unload` `{model?, config_id?}` → asks each matching provider to release what
  it reports holding (`keep_alive: 0` on Ollama), then **re-reads** the provider and reports that:
  `{providers: [{config_id, provider, attempted, freed, still_loaded, before, after,
  vram_before_bytes, vram_after_bytes, freed_bytes, note?, error?, errors?}],
  vram_before_bytes, vram_after_bytes, note}`. `freed` only lists a model the provider no longer
  reports; if it still lists it, `freed` is empty and `still_loaded` says which. `config_id` that
  the registry does not have → 404 naming it. Freeing is temporary: the next reply to that
  provider loads the model again and pays that load time once, which the returned `note` states.
- `GET /system/metrics/turns?limit=50` → most recent turns from the metrics table, pivoted:
  `{session_id, turn_id, ts, ttft_ms, duration_ms, chars}` (newest first; limit 1–500).
- `GET /system/failures?limit=25` → the provider failures this process still remembers
  (ADR-085): `{failures: [{ts, kind, stage, session_id, message}], remembered, dropped,
  capacity, window_start, note}`. `kind` is `provider.error` or `assistant.error`; `stage`
  is `llm` / `stt` / `tts`, or `turn` when an unexpected exception ended a reply and the
  server does not know which provider was involved. `message` is the same sentence the client
  was shown, built by `app/providers/failures.py` from the exception class, so it carries no
  provider address, port or key. **In memory only** — cleared by a restart, capped at 50,
  never written to disk; `dropped` counts the ones that already fell out, and `note` says
  that the matching line for each one is in the server log behind the Logs page (with a
  traceback where there was one — a `ProviderError` is logged as a warning line, an
  unexpected exception with its traceback). Limit 1–100.
- `GET /system/hardware` → what this machine can run (see ADR-045): `{hardware, sizing,
  fits, advice, not_measured}`. `hardware` carries only numbers a probe actually
  produced, each with the source that produced it (`memory_source`, `gpu_source`,
  `cpu_label_source`) and an `unknown` list for the gaps — nothing is guessed or
  shown as zero. `sizing` carries the bytes-per-parameter table, the overhead
  allowance and `"estimate": true`; `fits` is that arithmetic per model class
  (`fits` / `tight` / `will not fit` / `unknown`). `not_measured` names what this
  route never measures (throughput, latency): nothing here times anything.
  Detection runs the platform's own probes (dxdiag writes its report to a file),
  so the answer takes a couple of seconds on a Windows box.
- The status JSON includes `"stt": {"engine", "model", "mode": "segment"} | null` — null unless
  `LF_STT_ENGINE` is set (`mock` | `faster_whisper`). Segment mode = batch transcription after
  speech ends; never presented as streaming.
- The status JSON also includes `"tts": {"engine"} | null` — null unless `LF_TTS_ENGINE` is set
  (`mock` = tones, not speech; `piper` = real speech via `piper-tts`, optional dependency; `kokoro` = a Kokoro-FastAPI
  server reached over `LF_TTS_BASE_URL`, one request per sentence, `streaming_audio` deliberately not advertised).
- The status JSON includes `"llm_default_model": string | null` — what `LF_LLM_MODEL` chose for profiles that name
  no model, or `null` when nothing is configured, in which case the provider's **list order** decides (Ollama sorts
  by `modified_at`, so that default moves when a model is pulled). A profile that names its own model still wins.
- The status JSON includes `"session_reaper": {"on": bool, "ttl_s": int, "sweep_s": number}` — what
  `LF_SESSION_DISCONNECTED_TTL_S` really does (0 → `on: false`). The TTL counts from the moment a session's
  control socket or WebRTC peer is **lost**, never from silence: a live, quiet session is never reaped.
  `event_protocol` in the same response is read from the enum the wire Event validates against, so the number
  can never drift from what the bus emits.
- The status JSON includes `"recording_retention": {"on": bool, "max_sessions": int}` — what
  `LF_RECORDING_MAX_SESSIONS` really does (ADR-059, 2026-12-13: a **count of sessions** keeps its audio; the
  shipped default is 20, `0` → `on: false`, i.e. every session's WAVs stay until you delete them). Bytes and
  wall-clock age are deliberately not the knob: a byte quota can split a long call, an age limit keeps or drops
  by the calendar rather than by what the Conversations page counts.

## Speech & Expressiveness (`/api/v1/speech`) — ADR-036 expressive speech engine
- `GET /speech` → current preset `{style, custom, flags, style_prompt_preview}` plus an `engines`
  array — one entry per configured TTS configuration (and the env-level engine if any) with its
  **computed** capability report: `expressive_tags` (provider-native markup per directive key) and,
  per directive family (vocalization / fillers / emotion / delivery / timing), whether support is
  `native` (the provider advertises it), `approximation` (what the engine will really do: word forms,
  silence beats, speed/volume nudges — each family carries a plain-language `note`) or absent. The
  report is derived from each provider instance's advertised capabilities, never a hand-copied table;
  the mock engine keeps its tones-not-speech label.
- `PUT /speech` `{style: "natural"|"expressive"|"professional"|"custom", custom: "<json flags>"}` →
  422 with words on an unknown style or malformed custom flags (`{vocal: yes|sparse|no, fillers: bool,
  emotion: bool, delivery: bool, pause: no|short|all}`). Returns the merged `flags`. Persisted in the
  `app_settings` DB table (env `LF_SPEECH_STYLE`/`LF_SPEECH_CUSTOM` seed it); applies to turns that
  start after saving.
- `POST /speech/lab` `{text (≤600 chars), config_id?, voice?, speed? 0.5–2, steps? 1–50, seed?, pause? 0–1}` → speaks the text through
  the SAME expressive render path the live pipeline uses (markers `{laugh}` `{p:dramatic}` … honored
  natively or honestly approximated) and returns `{audio_b64 (WAV 16 kHz mono), metrics {ttfa_ms,
  wall_ms, audio_s, rtf, chunks, truncated}, provider, segments, marker_report, transcript, knobs,
  note}` — all timings **measured** at call time; `marker_report` lists, per marker in order, the
  substitute actually used (`kind` native/approximated/unavailable + `substitute` in words);
  `transcript` is the marker-free display copy (same as the live transcript/caption/log path);
  `knobs` states per knob what this engine consumed (`requested+applied` / `available, not set` /
  `not consumed by this engine`). `steps`/`seed`/`pause` are the goldfinch (flockspeech) knobs —
  asking an engine for a knob its stream call ignores answers 422 with words, never a silent no-op;
  unknown braces stay plain text and say so in `note`. 400 when no TTS engine exists; 404 unknown
  `config_id`; 502 provider failure (reported as
  words, never a silent fake). Audio is capped at 30 s (`truncated: true` beyond it).
- `GET /speech/expressions` (`config_id?` — omit for the ACTIVE TTS engine) → the honest expression-support
  report for the provider that will actually speak: `{provider {name, capabilities}, expressive_capable,
  provider_tags (verbatim, the provider's own claim), marker_style: "braces", marker_hint, engines}`
  with one entry per engine key (laugh/chuckle/giggle/sigh/gasp/breath/yawn, emotion, delivery,
  pauses): `kind` = `native` (provider tag — inserted by the engine, the user never types it) |
  `approximated` (exact substitute: word form in quotes, silence ms, speed/volume factor) |
  `unavailable` (`substitute: "none"`); `emotion`/`delivery`/`pauses` carry `per_value` maps.
  Computed through the SAME mapping `render()` uses (core/expressive `expression_support`) — it
  cannot promise what the provider does not have. 400 no active engine; 404 unknown `config_id`.
- `GET /speech/voices/{config_id}` → `{voices: [{id, language}], note}` as the engine lists them
  (empty list + note when the engine does not enumerate voices; a listing failure is reported in
  `note`, never hidden). The literal id `env` asks the engine this process **started with** — the id
  `GET /speech` prints for it — so a page never 404s on the engine it was handed (ADR-064).
- `POST /speech/voices` `{provider_type, endpoint?, model?, voice_dir?, api_key?}` → the same shape,
  for a card that is **not saved yet** (ADR-064): the set-up wizard asks for a voice list while the
  fields are still being typed. A throwaway adapter is built by the same factory saved cards use,
  asked once and shut down — never cached, nothing written, and the `api_key` is used once against
  the endpoint it belongs to and never echoed back. A provider whose required field is still blank
  answers an empty list with a `note`, not an error; unknown `provider_type` → 404.

## Provider configuration (`/api/v1/providers/configs`) — first-class STT / LLM / TTS setup
`kind` is `stt` | `llm` | `tts`; `config_id` is the `pcfg-…` id the app returns on create. Several
named configurations per category, exactly one `selected` (the category default); switching it is a
click, no rebuild. Responses carry configuration fields and `has_credentials` only — **never** the
credential value.
- `GET /providers/spec` → `{stt|llm|tts: {provider_type: {label, local, required, optional}}}` —
  what can be configured as the server sees it; the AI Providers page builds its Add form from
  this, so an optional field a local engine has no use for is never offered to the user.
  `faster_whisper`'s optional list carries the transcript-guard dials (ADR-038): `vad_filter`
  (true/false), `no_speech_threshold` (0–1), `log_prob_threshold` (−1–0), `beam_size` (1–10),
  `min_segment_duration_s` (0.05–5 s). A value outside those bounds is a **422 that names the
  field**; an omitted field keeps the shipped default, so the guard never silently switches off.
  `goldfinch`'s optional list carries the render dials its engine really takes (ADR-042):
  `speed` (0.25–4), `steps` (1–50, engine default 8 — fewer is faster and a little rougher),
  `seed` (0–2147483647, fixes the random voice variation) and `pause` (0–1 s of silence
  after each sentence except the last). A value outside those bounds is a **422 that names
  the field**; omitted fields keep the engine's own values, and asking another TTS provider
  for `steps`/`seed`/`pause` is a **422** — no card may offer a knob its engine ignores.
- `GET /providers/configs` → `{"stt": [...], "llm": [...], "tts": [...]}`; each item
  `{id, kind, name, provider_type, label, local, fields, has_credentials, selected, last_test}`.
- `GET /providers/configs/{kind}/{config_id}` — one configuration, same shape.
- `POST /providers/configs/{kind}` — add `{provider_type, name, …fields, api_key?}` → 201 the new
  config. Unknown `kind` → 404; unusable field set (missing endpoint for a hosted server, a field
  that provider has, `https://` endpoint with no key, bad name, speed out of 0.25–4.0, duplicate
  name) → **422** with the reason.
- `PUT /providers/configs/{kind}/{config_id}` — edit fields/name; 404 unknown id, 422 unusable result.
- `DELETE /providers/configs/{kind}/{config_id}` — remove (its credential is forgotten with it).
- `POST /providers/configs/{kind}/{config_id}/duplicate` → 201 the copy; 409 if the copy name is taken.
- `POST /providers/configs/{kind}/{config_id}/select` — make it the category default.
- `PUT /providers/configs/{kind}/{config_id}/credential` `{api_key}` — store (encrypted at rest);
  the response says `has_credentials: true` and never repeats the value. Empty key → 422 (use remove).
- `DELETE /providers/configs/{kind}/{config_id}/credential` — forget the credential.
- `POST /providers/configs/{kind}/{config_id}/credential/reveal` `{confirm: true}` — show the value
  once for copying; without `confirm` → 400, with no credential → 404.
- `POST /providers/configs/{kind}/{config_id}/test` — real probe, not a URL check: STT reachability +
  auth + model list + a silence transcription; LLM reachability + auth + model discovery + selected
  model + a streamed generation; TTS reachability + auth + voice discovery + synthesized speech
  verified as audio. `{ok, detail, latency_ms}` and stored as `last_test`.
- Credential entered in the app is Fernet-encrypted (key `secret.key` in the data dir) before storage;
  a live session keeps the providers it captured at creation, so changing a default never retargets it.

## One-click installs (`/api/v1/providers/install`) — see ADR-043
- `GET /providers/install/plans` → `{"docker": {ok, detail}, "plans": {"stt": [...], "llm": [...], "tts": [...]},
  "file": <path of the compose file this app owns>}`. Each plan is `{id, kind, label, mode, commands, writes,
  image?, port?, card?, blocked?, docker?, verify?, listening?, in_box?}` — the exact command, image, port and
  file the UI shows before anything runs. `mode` is `docker` (a vetted upstream image exists), `in-box`
  (this box already runs the wheel; `in_box: {wheel, importable, detail}`) or `manual` (no vetted image; the
  Providers panel shows the project's own commands). A GET starts nothing and writes nothing.
- `GET /providers/install/jobs` → `{"jobs": {service_id: {id, kind, label, status, steps: [{step, ok, detail}],
  detail, config_id?, last_test?, started_at}}}` — the progress the UI polls. Statuses are only ever
  `running`, `installed`, `manual`, `not_available`, `no_docker`, `compose_foreign`, `not_listening`,
  `listening_only`, `failed`.
- `POST /providers/install/{service_id}` `{confirm: true}` → 202 (no confirm → 400, unknown id → 404; already-running
  job → `{"status": "already_running"}`). The run writes this app's own deterministic compose file (foreign text on
  disk is refused, never rewritten), starts that ONE service with `docker compose -f <file> up -d <name>`, polls the
  service's own answer probe, and only then creates the provider card, tests that connection, and makes it the
  category default. `installed` means the probe answered; a container that started but never answers is reported as
  `not_listening` with nothing claimed installed.


- `GET /logs?level=&limit=&since=` → `{"records": [{"ts","level","logger","message"}], "returned", "window_start", "note"}` —
  the last 500 application log records, newest first. `level` must be DEBUG/INFO/WARNING/ERROR/CRITICAL
  (anything else → 422 with the list). `limit` is 1–500 (outside → 422 by the query constraint),
  `since` an ISO timestamp floor. Records start when the app attaches the ring handler at startup;
  nothing is persisted to disk by this route and nothing here is invented.

## Home Assistant (`/api/v1/ha`) — Phase 7 (REST calls + WebSocket state push)
Env-configured (`LF_HA_URL`, `LF_HA_TOKEN`, `LF_HA_ALLOWED_DOMAINS`). The token never appears in any response or log. The backend keeps a background HA WebSocket connection (`/api/websocket`, subscribe `state_changed`) that maintains an entity-state cache; it starts on first use and reconnects with capped backoff (1→30 s).
- `GET /ha` — the connection in force and whether it answers: `{configured, url, url_source, has_token, token_length, token_source, allowed_domains, domains_source}`, plus `push: {connected, since}`, `reachable` and `api_message`/`error` once a client exists. When nothing is configured it adds `hint`. `*_source` is `database` (saved on the Home & devices page), `environment` (`LF_HA_*` in `.env`) or `none`. The token value is in no response — see below. `push.connected` tells whether states are currently WS-pushed (else REST fallback).
- `GET /ha/settings` — the same shape plus `saved` (whether a row exists) and, when unconfigured, a `hint`. This is what the Home & devices page loads (ADR-094).
- `PUT /ha/settings` partial `{url, token, allowed_domains}` → the connection now in force. A saved value beats its `.env` counterpart **field by field**, and the running backend is rewired immediately — no restart, no rebuild. `token` is write-only: a string sets one, `""` drops the stored one so the environment value applies again, omitting the key leaves it alone; the response reports `has_token`/`token_length`, never the value. Omitting `allowed_domains` leaves the environment list in charge; sending `[]` means the assistant is offered no devices at all. 422 for a non-http(s) address, an address with credentials, a bad port, whitespace in the address, a domain outside `[a-z][a-z0-9_]{0,40}`, more than 24 domains, or a token longer than 4096 characters. The token is stored Fernet-encrypted in the `app_settings` row with the same key as provider credentials, and appears in no response and no log line.
- `DELETE /ha/settings` → forget the saved row; the `LF_HA_*` environment values are in force again.
- `POST /ha/settings/test` `{url?, token?}` → `{ok, stage, reachable, token_ok, entities, api_message, error, used_token, url}`, saving nothing. The root (GET /api/) proves only the address, and it is not always credential-free — the maintainer's instance answers 401 there when the token is bad, which is read as Home Assistant speaking rather than as a wrong address — so this route always performs an authenticated read as well. `stage` is `url` (cannot be reached, or not answering as Home Assistant), `auth` (the address is fine, that token is not) or `ok`. A draft token is used for the probe and written nowhere.
- `GET /ha/entities?domains=light,switch,climate` — filtered entities `{entity_id, domain, state, friendly_name}`. Served from the WS-pushed cache when the push link is connected; otherwise a point-in-time REST read.
- `POST /ha/call` `{domain, service, data}` → `{ok, changed, observed}`. `changed` is how many entity states Home Assistant *echoed* in its service-call reply — frequently zero on a real instance even when the device did change, so it is not the outcome. `observed` is what the backend read back for the entities the call named (e.g. `{"light.living_room": "off"}`), from the pushed cache when the websocket is live, otherwise a per-entity REST read; a target it could not read is simply absent. 403 if `domain` not allowlisted, 422 on malformed names; HA 401 → 502, unreachable → 503.
- Assistant tool loop (turns): when `ha_url` is set and the model reports `tools` (Ollama `/api/show`), turns offer `ha_list_entities` / `ha_get_state` / `ha_call_service` (domain enums = allowlist). Max 3 tool rounds per turn (`finish_reason: "tool_loop_limit"`); denials/HA errors come back as tool-result text, never exceptions. A successful call's tool result states the **read-back** state of each named target (`light.living_room is now "off"`); when no state can be read it says the command was sent and must not be reported as a device change (ADR-093). Emitted as `tool.call.started` / `tool.call.completed` events. If the call target matches the session's `ha_confirm_entities`, the call is parked (not run) and `tool.confirm.required` fires; resolving it via `POST /sessions/{id}/confirm` emits `tool.confirm.resolved`. See ADR-022.

## WebSocket
- `GET /ws/control?session_id=..&ticket=<pass>` — streams Event v1 messages (see EVENT_PROTOCOL.md).
  Client may send `{"type":"ping"}` → `{"type":"pong"}`; inbound text is capped at 8 KiB (over → error
  frame then close 1009), JSON that is not an object is answered with an error frame, not a crash.
  Gates, in order (ADR-071): `Origin` must be this same address or an entry of `LF_CORS_ORIGINS`
  (`*` allows all; a non-browser client that sends no `Origin` is let through) → close 4403; the
  `ticket` from `POST /sessions/{id}/ws-ticket` must exist, be unspent, unexpired and belong to
  `session_id` → close 4401; unknown/closed session → close 4409; a second connect takes the session
  over and the server closes the older socket with 4409, and that replaced socket does not run the
  disconnect bookkeeping for a call the live socket still carries.
  Legacy address form `?session_id=..&token=<ws_token>`: refused unless `LF_WS_ALLOW_SESSION_TOKEN=true`
  (which then also puts the session-lifetime token back in the `POST /sessions` response, and logs on
  each connect that the address holds a long-lived secret).
  What a rejected handshake actually looks like from the client: the refusal happens before the
  upgrade completes, so under uvicorn the peer gets a plain **HTTP 403 with no body** — the close
  codes above (4403/4401/4409) are what the handler passes internally and what the **server log**
  records with the reason. Which gate failed is never sent to the peer. Verified live, not assumed.
  On the socket's own disconnect the server tears down the session's WebRTC after a 10 s grace unless
  a WS reconnects.
