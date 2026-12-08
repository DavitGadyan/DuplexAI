# Realtime protocol

One WebSocket per session at `/v1/realtime`. Text frames carry JSON; binary frames carry audio. The schemas are generated from the Python contracts: `packages/event-contracts/schema/duplex.schema.json` and `packages/js-sdk/src/generated/contracts.ts`.

## Connecting

1. Your server creates a session with its API key: `POST /v1/sessions`. The response has `transport.connection_url` and a short-lived `client_token` (15 minutes, bound to that session).
2. The browser opens the WebSocket and sends, as its **first** message:

```json
{"type": "session.join", "token": "<client_token>", "last_sequence": 42}
```

`last_sequence` is optional. On a reconnect the server replays every durable event after it, then sends `session.reconnected`. Tokens expire, so fetch a new one with `POST /v1/sessions/{id}/token` before reconnecting.

The server closes with `4401` for a bad or expired token, `4408` when the session has ended, `4409` when a newer connection replaced this one, `4429` when the live-session limit is reached (retry later), and `4400` for a protocol violation.

## Client to server

| `type` | Fields | Meaning |
|---|---|---|
| `session.join` | `token`, `last_sequence?` | Authenticate and attach. First message only. |
| `audio.start` | `format` | Microphone on. Format is PCM16, 16 kHz, mono, 20 ms frames. |
| `audio.stop` | | Microphone off. An utterance in progress is closed as a turn. |
| `text.input` | `text` | A typed user turn. Same path as a final transcript. |
| `app.event` | `name`, `payload` | Application event, see below. |
| `task.cancel` | `task_id` | Cancel a background task. |
| `playback.progress` | `response_id`, `generation_id`, `played_ms`, `ended` | How much of a response the user heard. |
| `ping` | `t?` | Answered with `{"type": "pong"}`. |

Unknown types and extra fields are rejected with a `server.error` control message; the connection stays open until several errors accumulate.

`app.event` names: `app.page_changed`, `app.user_selection`, `app.form_updated`, `app.context_updated`, `app.user_confirmed`, `app.user_rejected`, `app.action_completed`, `app.action_failed`.

## Audio frames

Big-endian headers, then PCM16 little-endian samples.

| Direction | Layout |
|---|---|
| client → server | `0x01`, `u32 sequence`, PCM16 mono 16 kHz |
| server → client | `0x02`, `u32 generation_id`, `u32 sequence`, PCM16 mono 24 kHz |

**Stale audio rule.** `generation_id` increases whenever the agent's speech is cancelled or replaced. When the client receives `audio.output.cancelled` for generation *g*, it must stop playback and drop every frame with a generation of *g* or lower, including frames that arrive afterwards. Events and audio share the connection, so the cancel event always arrives before audio of the next response. The SDKs implement this; `staleFramesDropped` counts what was rejected.

## Server to client

Every event uses the same envelope. `type` repeats `event_type` for convenience.

```json
{
  "type": "transcript.final",
  "event_type": "transcript.final",
  "event_id": "evt_01M9…",
  "schema_version": "1.0",
  "organization_id": "org_…", "project_id": "proj_…",
  "session_id": "session_…", "conversation_id": "conv_…",
  "turn_id": "turn_…", "task_id": null,
  "sequence": 17,
  "timestamp": "2026-12-08T02:07:03.211Z",
  "source": "stt.faster-whisper-base",
  "trace_id": "5b8a…",
  "payload": {"text": "Find the latest quarterly report", "language": "en", "is_final": true}
}
```

- `sequence` is monotonic within a session. Ordering is per session, not global.
- Delivery is at-least-once: dedupe on `event_id`.
- Durable events are persisted and returned by `GET /v1/sessions/{id}/events`. Live-only events are `transcript.partial`, `agent.response.delta` and `agent.state`.

| Category | Events |
|---|---|
| Transport | `session.created`, `session.connected`, `session.reconnected`, `session.ended`, `transport.error` |
| Audio | `audio.input.started`, `audio.input.ended`, `audio.output.started`, `audio.output.ended`, `audio.output.cancelled` |
| Speech | `speech.started`, `speech.stopped`, `transcript.partial`, `transcript.final` |
| Conversation | `turn.started`, `turn.completed`, `agent.response.started`, `agent.response.delta`, `agent.response.completed`, `agent.interrupted`, `agent.state` |
| Tasks | `agent.delegate`, `task.queued`, `task.started`, `task.progress`, `task.waiting_for_tool`, `task.cancellation_requested`, `task.completed`, `task.failed`, `task.cancelled`, `task.superseded` |
| Tools | `tool.requested`, `tool.approved`, `tool.denied`, `tool.started`, `tool.completed`, `tool.failed` |
| Application | `agent.action`, `agent.action.rejected`, `app.event`, `app.action.completed`, `app.action.failed` |
| Listener | `listener.insight` |
| Errors | `error` |

`speaker.detected` is in the catalogue and is not emitted: no current speech model here supports diarization.

## Agent actions

```json
{
  "type": "agent.action",
  "payload": {
    "action_id": "act_…",
    "action": {"name": "ui.navigate", "payload": {"path": "/reports"}},
    "kind": "presentation",
    "requires_confirmation": false,
    "idempotency_key": "…",
    "origin": "voice_agent"
  }
}
```

Run the handler your application registered for `action.name`, then report `app.action_completed` or `app.action_failed` with the `action_id`. An action whose name you did not register should be reported as failed, not guessed at.

When `requires_confirmation` is true the action is `ui.request_confirmation`: show it and answer with `app.user_confirmed` or `app.user_rejected` and the `action_id`. The user can also answer by voice. The step it guards does not run until the answer arrives, and times out if none does.

Registered names: `ui.show_card`, `ui.update_component`, `ui.navigate`, `ui.highlight`, `ui.open_modal`, `ui.populate_form`, `ui.request_confirmation`, `workflow.start`, `workflow.cancel`, `notification.show`. `GET /v1/actions?project_id=…` returns each one's JSON Schema.

## Tasks and versions

A delegated request produces `agent.delegate` and `task.queued` at once, then `task.started`, `task.progress` and a terminal event. If the user refines the request while it runs, a second `agent.delegate` arrives with the same `task_id`, `task_version: 2` and `supersedes_version: 1`. Show the latest version. If a result for an old version arrives late you will see `task.superseded`, never a `task.completed` for it.

## Background agent over HTTP

To delegate to an existing agent, set the agent's `background_agent` to `{"type": "http", "endpoint": "http://<internal-host>/"}`. The platform POSTs the task request and reads NDJSON lines: any number of `{"type":"progress","step":"…","message":"…","percent":30}`, then `{"type":"result","result":{"answer":"…"}}` or `{"type":"error","message":"…"}`. `packages/python-sdk/duplexai/agent.py` implements the server side; `examples/http-agent/app.py` is a complete example.
