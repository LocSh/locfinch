# Event Protocol v1

All events flow from the backend to control-WS clients (`/ws/control`, opened with a single-use pass
from `POST /api/v1/sessions/{id}/ws-ticket` — ADR-071) as a single JSON
object per message (Pydantic `Event` model — `backend/app/events/schemas.py`).

**This file is a tested contract:** a guard in the maintainer's development record
(`backend/tests/test_event_protocol_docs.py`, not published here) checks that every
event type the code declares (`app.events.schemas.EventType`) is named here, that no event type is
documented which the code cannot emit, and that the stated protocol version matches
`EVENT_PROTOCOL_VERSION`. Keep new types in backticks so the guard can read them.

## Envelope

| field | type | meaning |
|---|---|---|
| `v` | int | protocol version — currently `1` |
| `type` | string | event type (table below) |
| `session_id` | string | owning session |
| `turn_id` | string | turn the event belongs to (`""` when not turn-scoped) |
| `generation_id` | int | generation at turn start — **consumers MUST drop events whose `generation_id` is older than the session's current generation** (ADR-004 invalidation; prevents stale deltas after an interrupt) |
| `request_id` | string\|null | correlation id, reserved |
| `ts` | RFC3339 UTC | server timestamp |
| `payload` | object | type-specific data |

## Types currently emitted

| type | payload | notes |
|---|---|---|
| `session.created` / `session.connected` / `session.closed` | `{}` | lifecycle |
| `user.speech_started` | `{start_ms, end_ms, prob}` (+`"barge_in": true` only when interruption mode is *aggressive* and it cut a live turn at once — in *smart* mode the interrupt, if any, arrives later as `assistant.interrupted`; in *disabled* mode it never appears) | VAD "looks like speech", **not** a transcript |
| `user.speech_stopped` | `{start_ms, end_ms, prob}` | end of a VAD segment |
| `assistant.thinking` | `{model}` | model flagged thinking; no hidden CoT is exposed |
| `assistant.response.started` | `{model}` | |
| `assistant.text.delta` | `{text}` | streaming token chunk |
| `assistant.response.completed` | `{text, finish_reason: "stop"\|"truncated"\|"tool_loop_limit"}` | full accumulated text; `tool_loop_limit` = the model kept calling tools past 3 rounds |
| `assistant.interrupted` | `{reason}` | exactly one per interrupted turn; `reason` = `"barge_in"`, `"user"`, … |
| `assistant.speech.started` | `{engine}` | v1-additive (ADR-086): published **once per generation**, the first time audio of that reply is handed to the downlink buffer — after the bytes are queued, not when synthesis merely started. It says the voice produced audio, **not** that a person heard it: delivery past this process is WebRTC's and nothing reports back from a browser speaker. A client may use it to retract a stale `stage: "tts"` complaint (ADR-079) |
| `assistant.error` | `{code, message}` | |
| `tool.call.started` | `{name, args}` | only when HA is configured AND the model reports tool support; `name` = `ha_list_entities`/`ha_get_state`/`ha_call_service` |
| `tool.call.completed` | `{name, ok, result}` | `result` is the text handed back to the model (truncated to 300 chars); denials are `ok:false` results, not errors. When a `ha_call_service` target matches the session's `ha_confirm_entities`, the call is **parked, not run**: this fires with `ok:false` + `"confirmation required…"` and `tool.confirm.required` follows |
| `tool.confirm.required` | `{confirm_id, name, args, expires_in_s}` | v1-additive (ADR-022): a service call on a confirm-listed entity was held for user approval — nothing executed. Resolve via `POST /sessions/{id}/confirm`. **Consumers should NOT drop these on generation-ID grounds** — a barge-in must not hide a still-live pending action |
| `tool.confirm.resolved` | `{confirm_result, approved, ok?}` | the parked action was approved (`ok`/result present, and it was re-run through the full allowlist) or denied (`approved:false`, nothing ran) |
| `provider.error` | `{message, stage}` | a provider stage failed during a call (ADR-079). `stage` is `llm` (the model call, which also raises `assistant.error`), `stt` (the ear: no transcript will arrive for that segment) or `tts` (the voice: the text is on screen but no sound follows). **One event per call** — the first failure only; every further instance goes to the server log. `message` is safe to show: for `llm` it is the adapter's own sentence, and for `stt`/`tts` it is built from the exception's **class**, never from provider text (ADR-083), so it reads `speech recognition failed: the speech engine could not be reached; the detail is in the log` rather than a bare `ConnectError` — and never an endpoint URL, port or key |
| `metrics.latency` | `{ttft_ms, duration_ms, chars, interrupted}` (+`reason` when interrupted) | emitted once per turn at completion or cancellation; `ttft_ms` = turn start → first text delta (null if cancelled before any) |
| `user.transcript.final` | `{text, engine, mode: "segment", start_ms, end_ms}` | only when an STT engine is enabled (`LF_STT_ENGINE`). **Segment mode**: transcript of a finished VAD segment, published after speech ends — not streaming partials |

## Reserved (defined, not emitted yet)
`user.transcript.partial` (would require a true streaming STT engine) and
`assistant.audio.chunk` (avatar/diagnostics only — browser downlink is WebRTC, not WS).
assistant.speech.started was in this list until ADR-086 made the voice pipeline emit it.

New types may be added within v1 (additive); envelope changes require a version bump.
