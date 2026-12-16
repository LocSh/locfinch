# Event Protocol v1

All events flow from the backend to control-WS clients (`/ws/control`) as a single JSON
object per message (Pydantic `Event` model — `backend/app/events/schemas.py`).

**Every event type named here is one the code declares** (`app.events.schemas.EventType`), no event is
documented that the code cannot emit, and the protocol version stated here is
`EVENT_PROTOCOL_VERSION`. Keep new types in backticks.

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
| `assistant.error` | `{code, message}` | |
| `tool.call.started` | `{name, args}` | only when HA is configured AND the model reports tool support; `name` = `ha_list_entities`/`ha_get_state`/`ha_call_service` |
| `tool.call.completed` | `{name, ok, result}` | `result` is the text handed back to the model (truncated to 300 chars); denials are `ok:false` results, not errors. When a `ha_call_service` target matches the session's `ha_confirm_entities`, the call is **parked, not run**: this fires with `ok:false` + `"confirmation required…"` and `tool.confirm.required` follows |
| `tool.confirm.required` | `{confirm_id, name, args, expires_in_s}` | v1-additive (ADR-022): a service call on a confirm-listed entity was held for user approval — nothing executed. Resolve via `POST /sessions/{id}/confirm`. **Consumers should NOT drop these on generation-ID grounds** — a barge-in must not hide a still-live pending action |
| `tool.confirm.resolved` | `{confirm_result, approved, ok?}` | the parked action was approved (`ok`/result present, and it was re-run through the full allowlist) or denied (`approved:false`, nothing ran) |
| `provider.error` | `{message}` | upstream (Ollama) failure |
| `metrics.latency` | `{ttft_ms, duration_ms, chars, interrupted}` (+`reason` when interrupted) | emitted once per turn at completion or cancellation; `ttft_ms` = turn start → first text delta (null if cancelled before any) |
| `user.transcript.final` | `{text, engine, mode: "segment", start_ms, end_ms}` | only when an STT engine is enabled (`LF_STT_ENGINE`). **Segment mode**: transcript of a finished VAD segment, published after speech ends — not streaming partials |

## Reserved (defined, not emitted yet)
`user.transcript.partial` (would require a true streaming STT engine), `assistant.speech.started`
and `assistant.audio.chunk` (avatar/diagnostics only — browser downlink is WebRTC, not WS).

New types may be added within v1 (additive); envelope changes require a version bump.
