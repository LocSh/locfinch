# EXPRESSIVE_SPEECH.md — the provider-independent speech engine (ADR-036, round 38)

Goal: the conversation should feel like talking to another person — laughs, sighs, pauses,
whispers, emphasis — while every real-time guarantee holds: first playable audio under 500 ms,
TTS faster than real time, playback starting before the response completes, and an interruption
killing all queued speech instantly.

## Where it sits
LLM (same generation) → **Expressive Speech Engine** (`backend/app/core/expressive.py`) →
provider adapter (`render()` output) → speak pipeline (`core/speak.py`) → downlink.
There is **no second LLM call**: the model itself decides delivery by emitting inline directives
while it writes the answer.

## Directive syntax (what the model emits)
- Vocalizations: `{laugh} {chuckle} {giggle} {sigh} {gasp} {breath} {yawn}`
- Delivery: `{d:whisper} {d:emphasize} {d:soft} {d:conversational} {d:enthusiastic}
  {d:reflective} {d:slow} {d:fast}`
- Emotion (tunes pacing/prosody per provider, never fakes events):
  `{e:neutral} {e:amused} {e:curious} {e:excited} {e:empathetic} {e:concerned}
  {e:reflective} {e:reassuring} {e:frustrated}`
- Pauses: `{p:short}` 260 ms · `{p:thoughtful}` 550 ms · `{p:dramatic}` 900 ms (real silence)
- Spoken fillers are words in the text itself ("um,", "uh,", "hmm,") — the presets instruct them,
  the engine never injects audio.

## Presets (settings page + `LF_SPEECH_STYLE`/`LF_SPEECH_CUSTOM`)
- **natural** — light disfluency, sparse vocalizations (at most one per message).
- **expressive** — full vocabulary, bounded (no laughter confetti: the prompt caps frequency).
- **professional** — no vocalizations, clean read, pauses only where punctuation asks.
- **custom** — JSON flags validated strictly on `PUT /speech`
  (`vocal: yes|sparse|no`, `fillers`, `emotion`, `delivery` booleans, `pause: no|short|all`);
  invalid JSON answers 422 with UI-readable wording — the UI never offers a control that lies.

## How markers reach the provider honestly
1. The orchestrator normalizes directives to corner-bracket placeholders (`⟦laugh⟧`, U+27E6/279D)
   inside the delta handler; a marker split across stream deltas is held (`split_partial`) until
   complete, so half a directive never leaks into text or TTS.
2. Placeholders survive the sentence splitter; `speak.py` queues sentences and **coalesces chunks**
   (ADR-039, see the section below) before calling `render(chunk, provider)` — placeholders are
   whole strings (`⟦laugh⟧`), so a merge seam can never chop a directive; `render()` then asks the
   **provider instance** (not a table) what it can do:
   `TTSCap.EXPRESSIVE` in `capabilities` + `expressive_tags()` (engine key → provider-native markup).
3. Rendering rules, strictest wins:
   - provider has a native tag → emit it (e.g. Goldfinch `⟦laugh⟧ → [laugh]`).
   - provider has none → **word forms as spoken words** (`laugh → "Ha, ha!"`) for laugh/chuckle/
     giggle/gasp, silence-only for sigh/breath/yawn (murmurs would be noise), real beat for
     `{p:*}`, volume/speed nudges for whisper/soft/fast/slow.
   - Nothing is ever substituted with prerecorded clips, and the Speech page shows per family:
     **Native support / Approximation available / Not supported** — computed, never hand-written.

## Speech chunking (ADR-039 — the answer is one voice, not a metronome)
The old pipeline synthesized ONE micro-sentence per call: prosody restarted at every call
boundary, so short clauses came out staccato ("broken up, almost robotic"). The speak
pipeline now coalesces **only text that is already waiting** in its queue:

- The FIRST chunk of a reply is the first sentence ALONE — first-sentence TTFA stays what
  the benchmarks measure (14–95 ms warm, Goldfinch/Piper, re-measured 2026-12-16 in
  `TTS_BENCHMARKS.md`; the tagged Goldfinch line 88–107 ms).
- Later chunks greedily join consecutive queued sentences, in order, while
  `join length ≤ LF_SPEECH_CHUNK_MAX_CHARS` (default 240) AND while either the running chunk
  or the next queued sentence is shorter than `LF_SPEECH_CHUNK_MIN_CHARS` (default 60): that
  clause rule is what stops short clauses from each getting their own call, while two full
  sentences keep their natural boundary. Sentences are joined with a SINGLE SPACE — no fake
  silence is inserted between plain merged sentences (punctuation carries the beat); explicit
  `{p:...}` beats stay real silence and the provider's own `pause` knob (goldfinch) flows
  through. `LF_SPEECH_CHUNK_MAX_CHARS=0` restores the legacy one-call-per-sentence granularity;
  the chunker **never waits** for more text — a chunk is built from what already arrived.
- Interruption honesty (measured + bounded, not claimed): the audible stop is unchanged —
  `ASSISTANT_INTERRUPTED` still clears the playback buffer within one frame, stale segments
  are rejected per yielded chunk and the in-flight iterator is `aclose()`d. What coalescing
  changes is how much synthesis work may be WASTED in flight after a barge-in: at most one
  coalesced chunk, i.e. bounded by `LF_SPEECH_CHUNK_MAX_CHARS` chars of text (~12 s of audio,
  and at Goldfinch RTF 0.03 that is under half a second of generation work) — discarded CPU
  work, never audio the user hears
  after the stop). Providers that stream per sentence (Goldfinch, Piper, Kokoro internal
  split) cancel at their own sentence granularity — the stop is never claimed to be
  sub-sentence; `sentences_spoken` still counts SENTENCES folded into calls, so every
  progress/interruption guarantee above still holds.

## Real-time guarantees (tested in test_expressive.py + test_speech.py)
- Sentence-level streaming: the first sentence is synthesized while the LLM still generates;
  measured warm sentence TTFA is 14–95 ms local (Goldfinch/Piper), 0.30–0.42 s against a LAN
  Kokoro server (both re-measured 2026-12-16, `TTS_BENCHMARKS.md`). Locally that gap is
  imperceptible; on the LAN server it is one fixed hop per sentence, still usually shorter than
  the LLM takes to write the next one.
- Bounded queues: pending text + sentence queue stay small; byte budgets enforced in PcmOutBuffer.
- Interruption: generation/turn IDs reject stale segments; the in-flight TTS iterator is
  `aclose()`d (providers cancel server-side/generatively), queued audio and queued expressive
  instructions are discarded, playback buffer cleared within one frame — a laugh already
  "decided" mid-flight cannot survive a barge-in.
- Warm keep: provider instances persist (round 34 pool discipline); Goldfinch cold-start
  0.3 s/voice is amortized once per process, measured cold ack 446 ms.

## UI surfaces
- **Speech & Expressiveness** (Configuration group): preset select + custom JSON + save;
  flags grid; per-engine capability cards with the three honest badges and the provider's
  native tag map verbatim.
- **Speech Laboratory**: type any text (markers allowed), pick a buildable engine, its voice
  (lists come from `GET /speech/voices/{config_id}`), speed 0.5–2× plus the knobs the engine
  consumes — `steps`/`seed`/`pause` only where the adapter takes them (goldfinch; asking another
  engine answers 422 with words, and `knobs` reports per knob what was applied). The response
  carries a **per-marker report** (`marker_report`: each marker in order → the substitute really
  used) and the marker-free `transcript` copy; unknown braces are kept as text and said so in
  `note`. Hear the WAV with measured ttfa/wall/RTF/chunks. Caps at 30 s of audio; results state "measured here".

- **AI Providers card (ADR-042)**: the same four dials — `speed`, `steps`, `seed`, `pause` —
  are fields on a goldfinch speech configuration, so LIVE spoken turns speak at the pacing the
  card stores (`_render_opts` merges card defaults under any per-request setting). Their meaning
  is flockspeech's own wording: `steps` default 8, "4 is faster, a little rougher"; `seed`
  "fixes the random voice variation"; `pause` is the silence "after each but the last"
  sentence. The card's connection test prints the dials in force, so the value the user sees is
  the value the adapter receives — never a claim about a knob the engine would ignore.

## REST (docs/API.md)
`GET/PUT /api/v1/speech` (status/preset), `POST /api/v1/speech/lab`,
`GET /api/v1/speech/expressions` (active engine or `?config_id=` — per-key honest support),
`GET /api/v1/speech/voices/{config_id}`. Admin-scoped.

## Engine-level rules that keep it honest
- Emotion tags tune delivery only where a provider can (speed/pause shaping); they never claim
  to steer a frozen model's prosody it cannot steer.
- Goldfinch's weak `[sigh]` and missing `[gasp]` are documented in TTS_PROVIDER_COMPARISON.md
  and in the open-items list of the development record, not hidden inside a badge.
- Mock TTS stays "220 Hz tones, not speech" even with markers present (tests pin it).
