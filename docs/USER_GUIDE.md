# LocFinch — User Guide (released as **0.4.1** on 2026-12-18; Phases 1–7 landed, Phase 9/10 hardening landed through round 58)

Honest snapshot: what you can actually use today, how to run it, and what is deliberately
not built yet. Updated as phases land.

![The LocFinch logo: a finch perched on a microphone inside a waveform ring, above the wordmark](../frontend/public/brand/logo-384.png)

## What is new in this release (0.4.1 — cut 2026-12-18)

Five things the maintainer's review of 0.4.0 named, each reproduced before it was touched.

- **A voice command works whichever language service you saved.** "Turn on the desk lamp" reached the permission gate with an **empty tool name** on an OpenAI-compatible or Anthropic card, so the assistant was told the tool did not exist and nothing on screen looked wrong. It only ever worked on an Ollama card, because that is the one shape the code understood. One tool-call shape now crosses between every adapter and the turn, in both directions, including the conversation history each of those servers insists on being shown back.
- **The provider test proves what the card claims.** "Tool calling verified" had been printed by sending the wrong kind of tool schema to the address and accepting a reply that several relays simply ignore. The probe now sends the schema that endpoint actually reads and looks for the echo. A card that has **never** been verified no longer gets device tools at all — a model that cannot call a tool used to invent a sentence instead of turning on the light, and that is worse than an honest "no".
- **A credential you typed can no longer travel in an error message.** Some HTTP libraries paste the request URL into their own failure text, and a key sitting in that URL was being copied into the saved provider detail, onto the call page, and into the Diagnostics ring. Those strings are scrubbed now, while the **address you typed stays visible** so the message still tells you what to fix.
- **Docker on Linux finds Ollama.** `host.docker.internal` is automatic in Docker Desktop and absent in native Docker on Linux, where the shipped default used to fail with a bare `ConnectError` naming nothing useful. Both compose files now map that name to the container's gateway; nothing changes on Docker Desktop, and you do not have to hard-code a LAN IP.
- **The slow-transcription reports have a name now: your machine was busy.** Decodes that took 3–8 s for a 2-second utterance happened while the *container* sat at 0.1–15 % CPU and the *host* ran at 88–100 %. That is starvation, not a broken decoder, so no refactor pretends to fix it. A **Decode threads** box on the speech card (1–32, blank keeps the library default) stops one decode from trying to command every core on a loaded box — stated as a mitigation, not a cure.
- **The latency numbers you see are the ones that were really measured.** The turn-latency probe used to report "46 ms to first audio" for audio that had already been playing for seconds. It now refuses to start a measuring turn until the previous answer has stopped, and prints how long it waited. The first run this produced on this box: **1.7–1.9 s** from the end of your speech to the first audible word of the reply, with transcription at 0.20–0.47 s and the language model's first word at 0.35–0.65 s. `docs/VOICE_AUDIT_2026-12.md` keeps the runs, the CPU witnesses, and a correction to how this product describes itself: speech recognition here is **segment** transcription (it works on the finished utterance), the assistant's voice arrives in sentence-sized chunks, and only the answer's text is genuinely streaming.
- **Words are no longer glued together while the answer streams.** Each piece of a reply used to be trimmed before it was sent to the page, so "Hello" and " there" arrived as **"Hellothere"** — and if you interrupted the assistant, that glued sentence was what got kept in the conversation. The pieces now keep the spaces the model wrote; only the finished message gets trimmed, which is where trimming belongs.
- **Two design documents, no new engine yet.** `docs/MEMORY_DESIGN_2026-12.md` separates what this app already keeps (conversation history, session context, whatever your provider remembers) from **actual persistent memory**, and proposes building it in the database you already run rather than adding a graph store or a hosted service. `docs/AVATAR_ECOSYSTEM_2026-12.md` separates **configuring** an avatar from **rendering** one, defines one renderer-independent state contract for the web page, Windows shell, Android and Home Assistant, and records what the named open-source avatar projects actually contain once you read their source and licences — including the trap that repeats: the code is MIT and the avatar assets often are not. Both are proposals awaiting the maintainer's decision, not shipped features.

## What 0.4.0 shipped (cut 2026-12-17)

None of this was in the tree published as 0.3.0 on 2026-12-15.

- **The box protects itself from its first request.** If you never set `LF_ADMIN_TOKEN`, the server makes one on its first start, keeps it in its own data folder across restarts, and demands it on every admin route — so a fresh deploy on a LAN is not an open administrative console. You read it once with `python -m app.admin_token --show` and paste it into the unlock card on each device.
- **Home Assistant is configured inside the app.** On the **Home & devices** page you paste the address and a long-lived access token, tick the device domains the assistant may act on, and press **Save and use now**; the running backend switches to it without a restart. Each field says whether the value in force came from this page or from `.env`. The token is write-only — the page reports its length, never the value — and it is stored encrypted in the backend's database. Nothing about your instance is in a committed file any more.
- **A device command is answered by the device.** "Turn on the desk lamp" ends with the assistant reading that lamp's state back and reporting `light.living_room is now "on"` — or `is still "off"` when nothing moved — instead of counting what Home Assistant's service call echoed (which, on a real instance, is usually nothing).
- **A provider that dies tells you which part died, and stays on the record.** A dead language model, speech recognizer or voice engine now produces an event with a stage and a plain sentence, the call page shows it, and the Diagnostics page keeps the last 50 such failures for the lifetime of the process.
- **The first reply arrives faster, and the reason is measured.** The speech model and the voice weight are loaded when a call starts rather than in the middle of the first sentence; the "~0.8 s to a transcript" estimate was replaced by a decomposition of where the time actually goes.
- **The pages were measured, not eyeballed.** Nothing scrolls sideways at phone width, every page has exactly one heading level one, every control you can type into has a name a screen reader can read, contrast is checked, a keyboard user can skip the menu, and changes that happen on their own are announced.

## What 0.3.0 shipped (cut 2026-12-13)

You do not have to do anything to get it: a normal deploy comes up voice-ready and keeps its own disk.
- **It listens and it speaks out of the box.** Speech-to-text runs on faster-whisper (`base.en`, CPU, a transcript about 0.7 s after you stop talking, of which 0.17–0.31 s is measured decoding; the first transcript of a call costs 1–3 s) and the assistant's voice is Goldfinch (flockspeech — 44 MB of int8 ONNX that ships inside the wheel, so there is no model to download, and it understands `[laugh]`/`[sigh]`/`[breath]`). Piper is installed too as the neutral fallback. Switching or turning either one off is a settings change on the AI Providers page, not an install step; the measurements behind those defaults are on record in docs/STT_EVALUATION.md and docs/TTS_BENCHMARKS.md.
- **Recordings stay bounded without anyone clicking Delete.** The newest `LF_RECORDING_MAX_SESSIONS` sessions (**20** by default) keep their two WAVs; older **finished** sessions are swept at start-up and whenever a recording stops. A session that is recording right now is never swept, and only the WAVs are removed — the session itself stays in the history list, because this product never stored the spoken words. Set `LF_RECORDING_MAX_SESSIONS=0` to keep every session's audio, which makes the manual delete on the Audio page the only way out. What the cap counts is **sessions**, not disk space and not calendar age, so a very long call still costs proportionally more (this gap is on record as an open item, not papered over).
- **The set-up page reads as three categories** — speech in, language, speech out — each with a named button per tool that opens that tool's details and its install card in the same place, and each printing the default it is using together with the switch that changes it. (It shipped as a row of hover icon buttons; the maintainer called that dense and said the defaults were missing, so it was rebuilt the next day — DECISIONS.md ADR-056 → ADR-062.) The addresses the menu names (`/setup`, `/voice`, `/overview`, …) still answer when you type them or bookmark them.
- **Auth is on from the first request** (ADR-070, 2026-12-16 — it supersedes ADR-060's dev-mode default): if you do not set `LF_ADMIN_TOKEN`, the server invents one on its first start, keeps it in its own data folder and demands it on every admin route, so `GET /api/v1/system` answers `auth: "token"` with `auth_source: "generated"`. Read that value with `python -m app.admin_token --show` and paste it once into the unlock card on the overview page **on each device** you use; `--rotate` replaces it. Serving admin routes with no token at all still exists, but only if you say so by name (`LF_ALLOW_UNAUTHENTICATED=true`). The port is still published on your LAN so a phone and a second PC work; what that posture protects and what it does not is written down in `SECURITY.md` at the repository root.
- **What this release deliberately does not claim** is unchanged from the last one, with one exception: an audible microphone in your own browser, TURN / trickle-ICE, the Whisper ASR and Kokoro-FastAPI one-click paths run end to end, MetaHuman pixel streaming, and any byte-or-date bound on the recordings disk. **Home Assistant has left that list**: the maintainer's real instance has been driven by voice through the container, with the outcome read back from the device (ADR-093), and its address, token and allowed domains are now set inside the app instead of in `.env` (ADR-094).


## What works right now
- **Assistant profiles** — create/duplicate/activate/delete profiles; the **Edit panel** on each card edits the system prompt, generation settings (temperature, top_p/top_k, repeat penalty, max tokens, seed, thinking on/off) and conversation history depth. Saved settings apply to turns that start after saving. Models are listed from your local Ollama (`ollama serve` running) with real capability data, and you can pull small models from the UI (explicit confirm before download). Deleting a profile that has session history is a two-step confirmation in the UI: the app first refuses silently (backend rule), then shows exactly how many sessions would be destroyed and only deletes them if you confirm that second prompt. History is never wiped silently.
- **Text turns with live streaming** — start a session, send a turn, watch tokens stream. Only one live turn per session; sending a new one interrupts cleanly. Each profile names its model on the card; a profile that names none uses `LF_LLM_MODEL` if you set it, and only if that is unset does it fall back to whatever model your provider happens to list first (that fallback is a guess, so setting `LF_LLM_MODEL` is what makes the model deterministic). The effective default is shown by `GET /api/v1/system` as `llm_default_model`.
- **Real-time microphone uplink (browser)** — on the Voice page, "Enable mic" sends your voice to the server over WebRTC. Silero VAD marks speech start/stop; if the assistant is talking when you start speaking, your profile's **interruption mode** decides what happens: `smart` (default) interrupts only after ~400 ms of sustained speech, `aggressive` interrupts instantly, `disabled` never interrupts. Pick it on the Profiles card; each session snapshots the mode when it starts. You'll see speech indicators and interruptions in the Live events panel.
- **Interruption API** — `POST /api/v1/sessions/{id}/interrupt` also works from scripts.
- **Diagnostics page** — real backend status as the server knows it: auth mode, TURN configured?, Ollama address, which speech engines are in use, and whether each saved service answers. Nothing here is a secret and nothing here is a guess. The page also lists **the provider failures this server still remembers** — the last 50 since it started, each with which part died (speech recognition, the voice engine, the language model) and the exact sentence the call in front of you was shown at the time. It says plainly that this is in memory and that a restart clears it, so an empty list is the server's real answer ("nothing has failed since it started"), not a page that forgot to load.
- **Conversation Inspector (the live turn, measured)** — this page shows the pipeline stage by stage for the session you are in, and every number is a difference between two real event timestamps on that turn: your speech ending to the full transcript, answer started to the first token, **answer started to the first audio of the reply**, answer started to the finished answer. The first-audio row is new this round (ADR-086): the voice now announces itself once per reply, at the moment it has made audio and put it on the way, so that row shows a real measurement where it previously had no choice but a dash. Its voice row says the voice **produced** audio and says plainly that whether it reached your speakers is not reported back — it no longer uses your own microphone as a guess about the assistant. A dash always means "no event pair on this turn yet", never a filler estimate.
- **General settings page (the speech cutoffs are yours to edit)** — the five speech-detector knobs live here, and each row shows the value in use, the range the server accepts, and takes your typing directly: the page never overwrites a number you are mid-way through changing, **Discard my edits** puts the saved values back, and a box that is blank or out of range is named in words rather than quietly fixed. Saved settings persist across restarts and apply to **new** sessions (a call already running keeps the settings it started with). The rule the form enforces is the hysteresis rule: the "silence that ends an utterance" threshold has to sit strictly below the "speech starts" threshold, so 0.5 / 0.5 is refused and 0.5 / 0.35 is not. The page never shows secrets; `GET /api/v1/system` is the same answer in machine form, including `vad_limits` (the ranges) and `vad_defaults`.
- **The model's GPU memory, and freeing it** — the General settings page has a **The language model in memory** card. It lists each AI service you have saved and what *that service* reports holding: for a local Ollama, the model name and the memory it occupies, in GB, taken from Ollama's own answer — never estimated from the model's name. `unload <name>` frees one model, `Free this provider's memory` frees what that service reports, and the line under the buttons says what actually happened in the service's own words afterwards: how many came free, or "nothing came free — the provider still reports N model(s) loaded", or "there was nothing loaded to free". A service that runs somewhere else (a hosted API) has no weights on your machine, and the card says so instead of showing an empty box; a service that is saved but not answering gets its failure named, not a zero that would look like freed memory. Freeing is temporary in the friendliest sense: the next reply to that provider loads the model again by itself, paying that load once — so the button is for "I am done talking, give my card back", not a setting. See `GET /api/v1/system/llm-loaded` and `POST /api/v1/system/llm-unload`.
- **Per-profile VAD overrides** — the Profiles Edit panel has five "vad overrides" fields (start/end speech probability, silence that closes an utterance, max utterance length, padding). Leave a field blank and that knob follows the global value on the General settings page; set it and it applies only to that profile's sessions, snapshotted when the session starts (editing the profile later doesn't change running sessions). If an override would push the end threshold at or above the start threshold, the save is rejected or — when global and override values mix that way — the end is clamped just below start and the clamp is logged. The Voice page policy strip lists exactly which overrides a live session is using.
- **Sessions survive browsing** — while a session is live the header shows "● session live · id"; you can move to other pages without dropping the mic or the assistant audio. The **Audio page** shows that session's real server-side counters (mic frames/seconds in, VAD segments, downlink frames incl. the honest silent-frame count, buffered assistant audio, assistant audio the assistant lost, assistant audio you interrupted), **input/output device selection** (input applies next time you enable the mic; output applies immediately in Chrome/Edge) and **live level meters** wired to the real streams (WebAudio RMS — a silent stream shows a flat bar).
- **A long answer is heard in full** — when the assistant gives you a story, several sentences arrive before you have finished the first one, and the server now waits for your speakers instead of piling up ahead of them and overwriting what you had not heard yet. The Audio page proves it with two numbers that are deliberately kept apart: **audio the assistant lost** should read 0.00 for every call, and **audio you interrupted** counts the speech you cut off yourself, which is not a loss. If the first number ever climbs, the reply was genuinely longer than your connection could carry, and the page says so in seconds.
- **Input gain (0–2×)** — a software volume for your mic that works *while* a call is live (slider on the Audio page, remembered between visits). The mic meter and everything the server does (VAD, STT, recording) see the post-gain signal, so at 0.00× the server truly hears nothing. The browser's own echo/noise processing runs *before* this stage.
- **Monitor my mic locally** — plays exactly what the server receives back through your selected output device. Useful to verify gain/devices; **use headphones** — speakers will feed back into the mic.
- **Call recording (server-side)** — "● Record this call" while the mic connection is live stores two 16 kHz mono WAVs per session (`mic.wav`, `assistant.wav`) under the data dir; Stop lists them with sizes and Download saves them. Deliberately **no single mixed file**: the two directions share no sample-accurate clock, so a mix would fake an alignment (see DECISIONS.md ADR-018). Retention is a shipped policy now (ADR-059, 2026-12-13): the newest `LF_RECORDING_MAX_SESSIONS` sessions (**20** by default) keep their audio and older finished sessions are swept at start-up and whenever a recording stops — the Audio page and the General settings card both print the cap that is live. A session that is recording right now is never swept; the Audio page's "recordings on disk" list shows every session's recording with its size and date, offers per-file Download, and a confirm-gated Delete removes the whole session folder. Recording must start while connected (the button says so otherwise).
- **An abandoned call cleans up after itself** — closing the tab (or the browser losing the socket) ends that session within about a minute: the mic and assistant audio are torn down server-side and a recording that was still running is finalized to both WAVs, so it stays downloadable from the Audio page. **Silence never ends a call** — a live session with nobody talking stays live. The Diagnostics page states the rule you are running under ("Session reaper: on · an abandoned session closes within 60s (swept every 5s)"), and `LF_SESSION_DISCONNECTED_TTL_S=0` turns the cleanup off.
- **A backend restart behind the page says so** — if the server restarts while you are talking, the page stops pretending the session is still there: the mic panel says the session no longer exists on the server and must be started fresh from the Voice page (it does not retry five times against a session the server forgot), and the header drops the session id, the policy chip, the live reply and any pending approvals, with a line saying the server knows whether the session survived. Deliberately stopping still reads `Status: closed`, not a lost-channel error. Reconnect across a restart remains unsupported in v1 — the honest answer is in the UI now.
- **Home Assistant page (Phase 7)** — the **Home & devices** page sets the connection itself now: paste the Home Assistant address and a long-lived access token, tick which device domains the assistant may act on, and press **Save and use now** — the running backend uses it immediately, no restart and no container rebuild. `LF_HA_URL` + `LF_HA_TOKEN` + `LF_HA_ALLOWED_DOMAINS` in `.env` still work and remain the fallback: a saved value wins **field by field**, and every value on the page says where the one in force came from (`this page`, `.env`, or `not set`). The token is **write-only** — the page reports its length and its source, never the value — and it is stored encrypted in the backend's own database. **Test this address and token** checks without saving and keeps the two answers apart: an address that is not answering as Home Assistant, and an address that is fine but rejected that token, are reported as different failures. Once linked, the page shows connection status plus your light/switch/climate entities with working Toggle buttons (service calls are limited to the allowed domains). The backend now subscribes to HA's WebSocket `state_changed` stream: the chip reads **"connected · live push (WebSocket)"** and the panel re-reads the pushed cache every 2 s, so a flip made anywhere (HA app, another automation) shows up on its own within ~2 s. If the push link drops the chip changes and the backend falls back to point-in-time REST reads — it always tells you which mode you are in. **The assistant can now operate HA from a conversation turn** — "turn on the desk lamp" makes the model call allowlisted tools (`ha_list_entities`/`ha_get_state`/`ha_call_service`, max 3 tool rounds per turn; tool activity shows as `tool.call.*` rows in Live events). Tools are only offered when the model itself reports tool support. You can also limit what a *profile's* assistant may touch: the profile editor's "HA allowed entities" field takes entity ids, domains or `domain.*` globs (e.g. `light.desk, switch.*`) and **narrows** — never widens — the global domain allowlist; a restricted assistant refuses other entities (the Voice page shows the restriction on live sessions, and it is snapshotted when the session starts). Empty = every entity in the allowlisted domains. The neighbouring **"HA entities needing approval"** field (`lock.front, climate.*`) adds a human check on top: a service call targeting one of those entities is **never run silently** — the assistant stops, tells you it wants to act, and an amber **"Approval required"** card appears on the Voice page showing the exact call and how long you have to decide. **Approve** runs it (still subject to the full allowlist — approval never bypasses the rules); **Deny** discards it untouched. Unanswered requests expire on their own (~2 minutes) and never execute. This works on text turns today, and on voice turns once an STT engine is enabled. A **real** Home Assistant instance has now been exercised end to end — the maintainer's own instance, with a spoken "turn the living room lights on/off" reaching the device through the container — and a command's outcome is reported by **reading the device back** before and after the call rather than by counting what the API echoed (ADR-093), so "turned on" is only said when the device is actually on. If HA is unreachable the page says so plainly.
- **First-run set-up page (the page the app opens on, "Start here")** — three cards, one per category:
  **speech in** (speech-to-text), **language** (the model that answers) and **speech out** (the voice).
  Above them one "How you want to run it" choice (local / hosted / mixed) drives which tools each card
  offers — an option the choice hides is still counted and named under the row, never silently dropped —
  and the banner states what the three categories are doing right now ("listening: … · thinking: … ·
  speaking: …"), while each card carries its own status and a "skipped — you can set it up later" note.
  Each card leads with **the default for this category**: the setup the server has selected, the fields it
  was saved with, and a `switch to` select plus `Make it the default`
  (`POST /api/v1/providers/configs/{kind}/{id}/select` — the same route the Providers page uses, so
  "default" means one thing in this product). A category whose value comes from the server environment
  instead of a saved card says so — "in use: the deploy default (`faster_whisper`) — no saved card names it
  yet" — rather than dressing an environment variable up as a choice, and the language card's model picker
  and the voice card's style row hang off that one line. Under the default sits **a row of named buttons,
  one per tool** this build knows about, each tagged with what it is (`the default now`, `one click`,
  `in this box`, `heard here`, `point at a server`, `paid service`, `not wired yet`). Pressing one opens
  that tool's own panel **in the flow of the page** — nothing on this page needs a pointer parked over it
  to be read (ADR-056's hover row is gone; ADR-062 replaced it) — and the panel carries the tool's details
  **and** its install path together: what the tool is, the project's own page, what it has to be given, the
  address its own docs state, whether this machine's report says it can host it, what the network scan
  heard answering, and **one install verdict** — this app's one-click card (the exact command, image name,
  port and file it would write, and an Install button that stays dead until you tick the confirmation on
  the card above it: the same panels the **Providers page** renders, reading the same server record — see
  ADR-043 and ADR-048), or "nothing to install" with the reason, or the note telling you to run it yourself
  for tools this app will not start. Moving the local / hosted choice changes what one click can install,
  because a panel only ever offers an install for the tool it is describing. The names the language card
  offers are ones it actually sees (e.g. `gemma4:12b` on a live Ollama). The reference material — the
  admin-token manual, the whole hardware report, every scan row, the voice and model name tables — sits in
  four closed folds at the bottom of the page, and the honesty box about the mock test engine stays open. The **Providers page** carries the same power plus the raw panels: it scans this machine in
  parallel with short timeouts (`GET /api/v1/providers/discover` — read-only, never changes config) and
  shows "detected on this network" cards naming the exact route that answered; anything not detected gets
  a "get a tool" panel with the exact pip command, a docker compose block and the upstream project page.
  The **voice presets** table (Kokoro voice ids with plain-language descriptions, Piper weights actually
  on disk, Goldfinch/Junco) comes from `GET /api/v1/providers/presets` — nothing is listed that is not real
  on your box. The status dashboard ("Where things stand") sits behind the wizard at its own address in
  the menu, and **typing that address works the same way** (round 47): every address the menu names answers
  with the page it names, so a bookmark or a link you pasted lands somewhere instead of on nothing. The
  renamed addresses keep working too — an old bookmark for the set-up page takes you to the wizard. An
  address this app never names still says not found; nothing here pretends a made-up address is a page.
- **The shipped voice defaults (ADR-058, 2026-12-13)** — out of the box the assistant listens with
  `faster_whisper` (`base.en` on CPU, a transcript about 0.7 s after you stop talking, 0.17–0.31 s of it
  measured decoding — `docs/STT_EVALUATION.md`; the first transcript of a call costs 1–3 s) and
  speaks with **Goldfinch** (flockspeech: two voices live inside the wheel, ~44 MB ONNX, CPU-only, native
  `[laugh]`/`[sigh]`/`[breath]`; acks answer in ~25 ms, ~30× faster than real time, `docs/TTS_BENCHMARKS.md`).
  `GET /api/v1/system` reports both engines and the model in force. The default Docker image installs
  faster-whisper, flockspeech (with the phonemizer + espeak-ng loader it needs) and **Piper**, so switching
  to the neutral Piper voice is a settings change, not an install. Set either variable **empty** and that
  direction is off (text-only answers, no listening); to keep a lean image, build with an empty `OPTIONAL_ENGINES`
  build arg and the app reports the engine it was asked for as not installed — in the engine's own connection-test
  words, never as a fake engine.

## What is NOT built yet (do not expect it)
- **Speech & Expressiveness + Speech Laboratory pages (round 38)** — the Speech page shows the assistant's speech preset (Natural / Expressive / Professional / Custom, saved on the server) and, per configured TTS engine, honest capability badges: **Native support / Approximation available / Not supported** — computed from each live engine, never a hand-written table. With Expressive, the assistant's own answer may direct delivery (`{laugh}`, `{e:amused}`, `{d:whisper}`, `{p:short}` markers); engines that understand markers natively (Goldfinch's `[laugh]`/`[sigh]`/`[breath]`) get them, everyone else gets honest approximations — word forms spoken as words ("Ha, ha!"), real pauses (260/550/900 ms), softer/quieter delivery — never prerecorded clips. The Speech Laboratory speaks any text you type (markers allowed) through any buildable engine, per engine with its voices listed, and shows the **measured** first-audio/total/RTF numbers for that very take. Listening samples exist under `docs/samples/` (real Goldfinch laughter/sigh/breath WAVs).
- **Assistant voice beyond those three engines is not built.** There is no fourth TTS engine and no voice catalogue outside them; the three that do exist are these, and one of them is now the shipped default (ADR-058, 2026-12-13): `LF_TTS_ENGINE=piper` gives **real speech** locally (adapter live-verified, round 20: the 63 MB `en_US-lessac-medium` voice downloads once into `LF_DATA_DIR/tts-voices`, warm first chunk ~0.05 s). `LF_TTS_ENGINE=kokoro` + `LF_TTS_BASE_URL=http://<your kokoro box>:<port>` speaks through a **Kokoro-FastAPI server on your network** (adapter live-verified end to end over the WebRTC downlink, round 35: one request per sentence, 24 kHz mono read from each response header and resampled to 16 kHz, 0.39 s for a short line / 0.64 s for three sentences, and the server's own default voice is used when `LF_TTS_VOICE` is empty; the server currently offers 72 voices, all listed in the Speech Laboratory's per-engine voice selector). A third engine is live: `LF_TTS_ENGINE=goldfinch` — flockspeech Goldfinch/Junco, **tiny expressive CPU-only voices** (44 MB ONNX shipped inside the wheel, no download step, no GPU used; native `[laugh]`/`[sigh]`/`[breath]`; measured on this box: acks answer in ~25 ms, ~30× faster than real time — `docs/TTS_BENCHMARKS.md`). The **shipped default is Goldfinch** now (ADR-058, 2026-12-13 — the maintainer's decision, recording ADR-037's measured recommendation: Goldfinch primary, Piper as the neutral fallback, Kokoro where its box exists); set `LF_TTS_ENGINE=piper` for the neutral local voice, or set it **empty** and the assistant answers as text only; `LF_TTS_ENGINE=mock` remains a plumbing check — short placeholder **tones, not speech**.
- **No streaming transcripts, no bigger whisper models, no other STT engine.** What is shipped is one engine, `faster_whisper` with `base.en` on CPU (ADR-058, 2026-12-13, measured in `docs/STT_EVALUATION.md`: about 0.7 s to a transcript, of which 0.17–0.31 s is measured decoding, and 1–3 s for the first transcript of a call), and it publishes **per-utterance segments only** — nothing here streams words, and no larger model is pre-downloaded. `LF_STT_ENGINE=mock` gives clearly-labeled mock transcripts (it is *not* recognizing words); set it **empty** and there is no listening at all.
- The MetaHuman page shows an honest phase notice, not working controls. (The Home Assistant page now shows real controls when configured.)
- Docker deployment: the image **was built and booted on this machine (round 35)** — the boot evidence is recorded in CHANGELOG.md — and a **real Home Assistant** now runs through that container (the maintainer's instance, driven by voice). What is still not proven inside it is **TURN** (crossing NAT). The dev quick start below is still the fastest path.

## Run it (development)
Prereqs: Python 3.12+ (3.14 tested), Node 18+, and [Ollama](https://ollama.com) running with at least one chat model (`ollama pull qwen3.5:latest` or any chat model) if you want replies.

```
# 1. Backend (from repo root)
cd backend
python -m venv .venv
.venv/Scripts/activate        # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000      # http://127.0.0.1:8000
#   verified equivalent, run from the repo root without activating the venv:
#   backend/.venv/bin/python -m uvicorn app.main:app --port 8000 --app-dir backend   (POSIX)
#   backend\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000 --app-dir backend
#   the speech engines ship on (ADR-058): faster_whisper + goldfinch. On a bare dev box
#   pip install -r requirements-optional.txt installs them; set either variable empty to opt out
#   set LF_ADMIN_TOKEN before exposing anything beyond localhost

# 2. Frontend (separate terminal)
cd frontend
npm install
npm run dev                           # open http://localhost:5173
```

### The admin token (`LF_ADMIN_TOKEN`) — do you need one?

**You do not have to decide that any more: the server always has one** (ADR-070). With
`LF_ADMIN_TOKEN` unset the app generates a token on its first start, writes it as
`admin_token` inside its own data folder (`LF_DATA_DIR`; in the shipped container that is the
`locfinch-data` volume) and demands it on every admin route, so `GET /api/v1/system` reports
`auth: "token"` and `auth_source: "generated"`. Nothing is secret about where it is, and nothing
prints it: ask deliberately with `python -m app.admin_token --show` (in Docker,
`docker compose exec orchestrator python -m app.admin_token --show`) or replace it with
`--rotate`. Serving admin routes unauthenticated is still available for a development machine,
but only by name — `LF_ALLOW_UNAUTHENTICATED=true` — and such a box deliberately creates no
token file; `auth: "dev"` then says so, and the Start-here page says the same on its own card.

To supply your own value instead, hand it to the server **before** you launch it, one of two ways:

```
# make one (any shell, any python):
python -c "import secrets; print(secrets.token_urlsafe(32))"

# a) in the shell that starts the app — lasts until that window closes
$env:LF_ADMIN_TOKEN = (python -c "import secrets; print(secrets.token_urlsafe(32))")   # PowerShell
export LF_ADMIN_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(32))")  # sh/bash

# b) in a plain-text file named .env, kept **in the folder you launch the app from**:
#    the repo root if you start it the documented way (... -m uvicorn app.main:app --app-dir backend),
#    backend/.env if you launch from inside backend — that file holds one line:
LF_ADMIN_TOKEN=<the token you just printed>
```

The app reads exactly one `.env`: the one beside the running process. `.env.example` in the repo
root is a template you copy from, never read on its own, and a shell variable set this way wins
over the file. Changing the token means restarting the server.

The browser has to send the same token back once, then it is remembered in that browser:

```js
localStorage.setItem('vf_admin_token', 'your-token')
```

then reload — every request the UI makes carries it as a bearer token. A wrong or missing token
is refused (401) and the pages say what happened; nothing is half-applied. Guessing is throttled
(ADR-072): more than ten wrong tokens a minute from one address gets a 429 and a message telling
you to read the token in force, while the **correct** token keeps working from that same address —
a throttle here never locks out the person holding the key. The same card's
**Clear the remembered token** control removes the stored value from that browser. The token never travels back out: no read route echoes
it, it stays out of log lines, and the status route says only `"token"` or `"dev"`, plus where the
token came from (`"env"` / `"file"` / `"generated"` / `"none"`).

## What the setup wizard says about this machine

**The hardware card.** Before the set-up page asks what you want, it reads what this machine reports
about itself (`GET /api/v1/system/hardware`) and answers in plain words: the largest model size
that runs comfortably, and for every size whether it fits, fits tightly, or does not fit. The
numbers come from the tools your own operating system ships (the DirectX report on Windows,
`/proc/meminfo` and `nvidia-smi` on Linux), and each figure names the tool that produced it. A
tool that could not answer leaves that line out and says the value is **unknown** — the card never
shows zero for a gap, because a "0 GB" is the one thing a reader would otherwise trust.

The size answers are an **estimate**, and the card prints the arithmetic it used: bytes per
parameter for the quantization you pick, plus a working allowance. That is why the card also says
what is *not* measured — nothing here times how fast a model answers. Speed is what the test on a
tool's own panel measures against the service you actually chose, so read the size card as "will it
fit" and the test card as "how fast it is".

**Where each default is set.** All three categories answer that question in the same place: the first
line of each card names what is in use, and the `switch to` select on that same line moves the default
to any setup you have saved there (`Make it the default` writes it, and changes that category only —
the server keeps every setup you saved). If the line reads "in use: the deploy default
(`faster_whisper`)", no saved card names that category yet: the value comes from the server
environment (`LF_STT_ENGINE`, `LF_TTS_ENGINE`), and pressing a tool's button and saving it is what puts
a named card on top of it. Turning a category off is still an environment choice — set its engine
empty — and is deliberately not offered as a card.

**More than one local language model.** The language card lists Ollama, llama.cpp's
server, LM Studio, KoboldCpp, GPT4All, vLLM and LocalAI. All of them speak the same chat surface
this app already drives, so nothing new was written to reach them — each one's own docs were read
before it was offered, and a default address is printed only where those docs state the port
(llama.cpp 9931, LM Studio 1234, GPT4All 4891); the rest ask you for the address instead. Only
Ollama keeps an Install button: the others need a model file picked first, so this app does not
start them — it saves the address they answer to and tests it. Each card carries that project's
own download page, and a size recommendation is never an install instruction.

## Using the Voice page
1. **Start session.** 2. (Optional) pick a profile and type a long question ("tell me a long story…") to get a streaming reply. 3. **Enable mic** — accept the browser microphone prompt. While a reply is streaming, start talking: the reply stops with `assistant.interrupted (reason=barge_in)` and the indicator shows when you're speaking.
4. **Stop session** tears everything down (audio, mic, events).

Mic needs a **secure context**: `http://localhost` or `https://…` — plain `http://192.168.x.x` will block getUserMedia. Use `localhost` for the dev server (Vite binds localhost, not 127.0.0.1).

### Speech-to-text (on by default since ADR-058)
The default install detects speech (VAD) **and** transcribes it: `LF_STT_ENGINE=faster_whisper` with `base.en` on CPU, a transcript about 0.7 s after you stop talking (measured in `docs/STT_EVALUATION.md`: 0.17–0.31 s of decoding, plus the end-of-speech tail; the first transcript of a call costs 1–3 s). Set the variable **empty** to run with no listening, or point it at the built-in deterministic mock to exercise the pipeline without a download — the mock is labelled and is *not* recognizing words:

```powershell
# built-in deterministic mock (no download) — proves the pipeline end to end
$env:LF_STT_ENGINE = "mock"

# or the shipped segment engine (batch: 0.17-0.31 s per segment, measured in
#   docs/STT_EVALUATION.md; NOT streaming) --
# already installed in the default Docker image; on a bare dev box it needs
#   backend\.venv\Scripts\pip install faster-whisper     (downloads model weights on first use)
$env:LF_STT_ENGINE = "faster_whisper"   # $env:LF_STT_MODEL = "base.en" by default
```

After a speech segment ends you'll see a "you (stt: …, segment mode)" bubble on the Voice page and a `user.transcript.final` event. A transcript never arrives while you're still talking — that would require a true streaming engine, and we won't pretend otherwise.

### Assistant voice replies (on by default since ADR-058)
The WebRTC downlink exists on every session (a silent audio track until something writes audio), and by default something does: the shipped engine is **goldfinch** (flockspeech — expressive, CPU-only, its voices live inside the wheel so there is no download step). To change the voice rather than turn it on:

```powershell
$env:LF_TTS_ENGINE = "goldfinch"   # the shipped default; $env:LF_TTS_VOICE = "" = flockspeech's own "goldfinch" ("junco" is the neutral reading voice)
$env:LF_TTS_ENGINE = "piper"       # the neutral local fallback: real speech, voice downloads once into LF_TTS_VOICE_DIR
$env:LF_TTS_VOICE  = ""            # empty = the engine's own default (piper: en_US-lessac-medium); any piper voice name works
# or speak through a Kokoro-FastAPI server you already run:
$env:LF_TTS_ENGINE = "kokoro"
$env:LF_TTS_BASE_URL = "http://YOUR-KOKORO-BOX:8880"   # your Kokoro box; required for engine=kokoro
$env:LF_TTS_VOICE = ""            # empty = the server's own default_voice (currently af_heart, 72 voices on that box)
# $env:LF_TTS_MODEL = "kokoro"    # optional; empty already means kokoro (the server also serves tts-1, tts-1-hd, gpt-4o-mini-tts)
# set LF_TTS_ENGINE empty and the assistant answers as text and stays silent;
# "mock" = 220 Hz tones, a plumbing check and NOT a voice
```

The Voice page then shows a **Voice replies** checkbox (per-session toggle; barge-in stops the audio immediately) labeled with the live engine, e.g. "(engine: piper)". Honest labeling: with `mock` you hear tones, not speech — with `piper`, `kokoro` or `goldfinch` you hear a real synthesized voice. Which engine and which voice speak in a call is the **AI Providers** choice: the selected text-to-speech card carries both the engine and its `Voice` field, and the live call really uses them (an engine set in the environment only applies while no card exists yet). The **Speech Laboratory** lists each configured engine's voices and speaks text you type with the one you pick (measured numbers shown), but no **per-profile** voice picker exists yet — every profile still speaks with the one selected engine.

### Changing the voice mid-conversation (ADR-064)
The Voice page carries a second control under that checkbox: **this conversation answers in**. It is a dropdown, and the names in it are the running engine's own answer — the page asks the engine that is actually speaking (`GET /api/v1/speech/voices/{config_id}` with the literal id `env`, the engine the process started from) rather than keeping a list of its own, so nothing on screen is a name somebody typed into the app months ago. What changes when you pick one:

- the choice is **this conversation's**, not the engine's and not the card's — the AI Providers card still decides which engine and which default voice exist, and a different browser or a fresh conversation starts from the card again;
- the browser remembers your last choice (in that browser, on that machine) and sends it when a conversation starts, so you do not re-pick it every time;
- the change lands on **what is spoken next**: a sentence already on its way to your ears finishes first, because the downlink reads the voice one sentence at a time;
- `(what the engine was built with)` puts it back — that is the card's or the environment's voice, and the session reports which name it is holding, so the page never guesses.

An engine that will not enumerate voices (the mock, or a server that has no voices endpoint) prints its reason next to the dropdown instead of showing an empty box, and the engine still decides whether a name it cannot list is one it has.

### The voice and speed fields fill themselves in (ADR-064)
On **Set up** and **AI Providers**, a tool's `Voice` field is now a dropdown wherever the tool takes one, and the options come from the service itself:

- a **saved card** asks itself by id (`GET /api/v1/speech/voices/{config_id}` with that card's id) the moment you open it;
- a setup **you have not saved yet** is asked from the fields as you typed them (`POST /api/v1/speech/voices`): the server builds a throwaway adapter from those fields, asks it once, shuts it back down and keeps nothing — your key is used once, against the address in the same request, and is never echoed back;
- the names a tool's **own documentation** prints are offered alongside, labelled as documentation rather than as live answers;
- the text box underneath still takes a name you know, because a service may have a voice it will not list.

If the list comes back empty the page says why in the service's own words ("a field that provider needs is still blank: weights_dir"), and an **ask this tool directly** button re-asks after you finish typing an address — the pages ask when a form opens and when you tell them to, not on every keystroke. Speed fields start at **1** rather than blank: the server rejects an empty value and treats a missing one as 1.0, so the box now pre-fills the truth instead of inviting a guess (the accepted range on a card is 0.25–4; the Speech Laboratory's own body allows 0.5–2). The three categories — listening, thinking, speaking — also read as three kinds of card now, each with its own left rule and wash in the colour that category already carries elsewhere; each card still says in words which category it is, so the colour is never the only signal.

### When your spelling and the engine's spelling differ (ADR-065)
A card saved before this round can hold a voice the engine really has, written a different way — `Goldfinch` where the engine answers `goldfinch`. The pages now recognise that: the dropdown points at the row your name refers to, and one line appears under it saying so, e.g. *“this field says “Goldfinch”; this setup lists the same voice as “goldfinch” — press use to take the spelling it answers to”*, with a **use “goldfinch”** button beside it. Nothing is rewritten on its own: your text stays in the box, and the field only changes when you press. On a saved card, press and then **Save changes** to store it; on the Voice page the same press moves the spelling into the conversation's own voice. Matching ignores upper/lower case only — a name that really is a different voice still shows as unmatched.

Piper is the one speaking tool that fetches its own weight, so a name its documentation prints but this machine has not downloaded yet is a **wait, not a broken setup**. Pick such a name and the form says what will happen: the weight is fetched the first time Piper has something to say, that first reply waits for it, and it lands in `LF_TTS_VOICE_DIR` — left empty, that is `LF_DATA_DIR/tts-voices`, the same folder the app reports from `GET /api/v1/providers/presets` and the folder a container keeps on its data volume, so a weight you waited for survives a rebuild. A card that names its own **Voice folder** keeps that folder, and the sentence names that one instead.

## One-click set-up (the Install button on the AI Providers page)
Under each category's saved cards there is a **One-click set-up** block: a dropdown of every option this
machine can honestly offer, and an **Install** button. Nothing runs when you open the page and nothing runs
when you pick an option — the option first draws a card that says exactly what the button will do: the full
command (`docker compose -f docker-compose.services.yml up -d ollama`), the image, the port, the route the
app will poll to decide whether the service answers, the file it will write next to the repo's own compose
files, and the provider card it will save. The button stays disabled until the checkbox on that card is
checked — the second click is the confirmation, and `POST /api/v1/providers/install/{service_id}` answers
400 while `confirm` is not `true`.

The options come in three honest shapes:
- **one click installs it** — only for the three services whose upstream image a vetted upstream already
  publishes: **Ollama** (ollama/ollama:latest, port 11434), **Whisper ASR web service**
  (onerahmet/openai-whisper-asr-webservice:latest, this machine's port 9003, transcribing with faster-whisper)
  and **Kokoro-FastAPI** (ghcr.io/remsky/kokoro-fastapi-cpu:latest, port 8880). Those images and ports are the
  same ones the page's own "get this tool" panels publish — no install URL is invented anywhere.
- **nothing to install — this box runs it** — faster-whisper, Piper and Goldfinch (flockspeech) already sit as
  wheels inside the app's own environment. The button writes the provider card and connection-tests it; it
  downloads and starts nothing, and the card's own words say "nothing was downloaded or started".
- **manual: no vetted image here** — Piper's HTTP server and a generic OpenAI-compatible endpoint you host
  yourself have no vetted upstream image, so the app refuses to guess one: the button runs nothing and the
  card points at the project's own documented steps.

What the app actually does after the second click, in order: probe the docker daemon, refuse to rewrite a
compose file that carries text it did not write (your edits are never clobbered — installing a second option
into a file the app itself wrote instead **adds** it to that same file), write its
own deterministic compose file, start **only** that one service, wait until the service answers its own
health route, and only then create the provider card, run its connection test and make it the default for
that category. `GET /api/v1/providers/install/jobs` shows those steps as they finish. A container that
starts and stays silent ends as **not listening** with nothing claimed as installed, and a service already
answering on its port is never started a second time — the job says "reused what is already running". The
waiting is bounded (900 s for the start, 90 s for the answer, probed every 2 s), and the log tail the tool
printed is quoted back to you rather than reworded.

- **"Why do I hear/see words nobody said?" (transcript invents speech)** — that is the well-known Whisper silence/noise hallucination: a segment of background noise or a faint breath gets decoded into plausible-looking text, and with library defaults that made-up text then seeds the next window, so the loop repeats ("Okay. Okay. All right. … Bye. Bye. Bye…"). The shipped faster-whisper adapter now guards against it: decoding runs with `condition_on_previous_text` off and a tighter confidence threshold, and a transcript guard drops segments that are not speech, low-confidence, over-repetitive, repeats of the previous segment, or audio under 0.30 s. Every drop is logged (INFO, with the reason) and counted on the engine — the Providers page's connection test states how many segments were rejected since start. When **everything** in a segment is rejected the transcript comes back empty, which means *no speech*: no "you (stt: …)" bubble appears and **no empty user turn is created**. Those dials are now settable per speech-to-text configuration on the AI Providers page — the card carries a voice-activity switch, the two confidence thresholds, the decoding beams and the minimum clip length, each showing the range it accepts; leaving one blank keeps the shipped value. They are still not environment knobs, so no setting name exists for them.
- **The voice sounds cut up, or the beat between sentences feels wrong** — the pacing dials sit on the **speech card** on the AI Providers page, and a goldfinch card can carry all four knobs its engine really takes: `speed` (0.25–4, where 1 is the engine's own rate), `steps` (generation steps, 1–50; the engine ships 8 and its own note says "4 is faster, a little rougher"), `seed` (0–2147483647 — the same number replays the same voice variation) and `pause` (silence after each sentence except the last, 0–1 second, engine default 0.25). Leave one blank and the engine keeps its own value; the card's connection test prints the dials in force, so what you see is what the engine receives. A dial only exists where the engine has it — asking a Piper card for `steps` is refused, never quietly ignored. For one-off tries, the **Speech Laboratory** offers the same knobs per request and answers 422 with words for knobs an engine does not consume.
- **"Mic permission denied"** — re-allow in the address-bar site permissions; check you're on localhost/https.
- **Assistant interrupts itself while speaking** — speaker output can re-enter the mic and look like your speech (barge-in). The app requests browser echo cancellation (plus noise suppression and auto gain) on every mic capture, and it works well on laptops; if your setup still self-interrupts, use headphones.
- **"No microphone device found"** — the browser sees no input device (check OS sound settings).
- **No models on the Profiles page** — Ollama isn't running or `LF_OLLAMA_BASE_URL` doesn't match (default `http://127.0.0.1:11434`).
- **Assistant never responds** — the selected model must exist in Ollama; try the pull button or `ollama pull <name>`.
- **WebRTC fails on a LAN IP** — v0 signaling has no TURN; same-machine and plain-LAN (host candidates) work, but crossing NAT needs a TURN server (config env: `LF_ICE_TURN_URL/USER/PASS`, currently untested, and an open item in the development record).
- **Backend refuses to start with "…secret.key is not a usable Fernet key"** — the file in your data dir was edited, truncated or copied with an extra newline. Nothing you did wrong is recoverable for data encrypted with the old key; either restore the original file, set `LF_SECRET_KEY` to the original key, or delete the file to start fresh (that's what the error tells you).
- Backend log lines you should expect: `audio pipeline ended: MediaStreamError()` and `webrtc …: closed` after you stop — that's normal teardown, not an error.
