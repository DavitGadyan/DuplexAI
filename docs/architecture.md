# DuplexAI architecture

DuplexAI is a self-hosted voice and agent orchestration platform. A user talks to a fast **Voice Agent**; slow work goes to a separate **Reasoning Agent**; the agent and the application exchange typed events in both directions. Every model runs on infrastructure the operator controls. This document describes what is built in this repository. `spec.md` is the requirement; where the two differ, the difference is listed under [Deferred](#deferred).

## Processes

```mermaid
flowchart LR
    B[Browser<br/>voice SDK + React hooks] <-->|WebSocket: JSON events + binary audio| API
    W[Next.js server] -->|REST with API key| API

    subgraph edge["edge network"]
        API[api<br/>REST /v1 · realtime gateway · Voice Agent]
        W
    end

    subgraph backend["backend network (internal)"]
        PG[(PostgreSQL + pgvector)]
        R[(Redis)]
        N[(NATS JetStream)]
        EW[event-worker]
    end

    subgraph inference["inference network (internal, no outbound route)"]
        LV[llm-voice<br/>llama.cpp]
        LR[llm-reasoning<br/>llama.cpp]
        STT[stt<br/>faster-whisper]
        TTS[tts<br/>Kokoro ONNX]
        EMB[embeddings<br/>llama.cpp]
        RER[reranker<br/>llama.cpp]
    end

    RA[reasoning-agent<br/>LangGraph · tool gateway · MCP]

    API --- PG & R & N
    RA --- PG & R & N
    EW --- PG
    API --> LV & STT & TTS
    RA --> LR & EMB & RER
```

| Process | Code | Responsibility |
|---|---|---|
| `api` | `services/api`, `services/session-manager`, `services/realtime-gateway`, `services/voice-agent` | REST `/v1`, session lifecycle, WebSocket gateway, Agent 1 runtime, action router |
| `reasoning-agent` | `services/reasoning-agent`, `services/tool-gateway` | Agent 2: LangGraph workflow, local RAG, tool gateway, MCP client |
| `event-worker` | `services/event-worker` | Orphaned-task reaper, retention, post-session evaluation |
| `llm-voice`, `llm-reasoning`, `embeddings`, `reranker` | llama.cpp server image | OpenAI-compatible local model servers |
| `stt`, `tts` | `services/stt-server`, `services/tts-server` | faster-whisper and Kokoro behind small HTTP/WebSocket servers |
| `web` | `apps/web` | Example application and console |

It is a modular monolith with separate worker and model processes (spec §3.2). Service boundaries are separate Python packages with one-directional imports, so a package can be moved into its own process later. One `api` process owns a live session; running several requires session affinity at the load balancer.

## The two agents

**Agent 1, the Voice Agent** (`services/voice-agent/duplex_voice/session.py`) owns the audio channel. One session runs this pipeline per user turn:

```
mic PCM → VAD → turn detector → STT → dialogue model → sentence splitter → TTS → client
```

- Turn-taking, endpointing, barge-in thresholds, task lifecycle and permission checks are deterministic code (`turns.py`, `coordinator.py`, `actions.py`). The model never decides them.
- One streaming model call per turn returns grammar-constrained JSON: `route`, then `say`, then `query` and `target`. `say` is streamed to TTS sentence by sentence while the rest is still being generated (`foreground.py`, `text.py`).
- Which routes are offered depends on state: no `cancel_task` when nothing is running, no `delegate` outside hybrid mode.
- It never waits for a background result and never lets the Reasoning Agent write audio.

**Agent 2, the Reasoning Agent** (`services/reasoning-agent/duplex_reasoning/`) is a LangGraph workflow: `plan → retrieve → tools → synthesize`. Retrieval and every tool call go through the tool gateway. The result is validated against a schema; citations are constrained to sources that were actually retrieved, and retrieved text is treated as untrusted input. A task can instead be forwarded to an existing customer agent over HTTP (`worker.py`, `packages/python-sdk/duplexai/agent.py`).

### Task protocol

The agents talk only through the bus (`packages/core/duplex_core/bus.py`, contracts in `packages/agent-contracts`).

| Subject | Kind | Content |
|---|---|---|
| `duplex.tasks.requested` | JetStream work queue, explicit ack | `TaskRequest` with `task_id`, `task_version`, `correlation_id`, `idempotency_key`, `deadline_ms`, a bounded context snapshot and `allowed_tools` |
| `duplex.tasks.events.<session_id>` | JetStream, acked by the session | started, progress, tool activity, completed, failed, cancelled |
| `duplex.tasks.cancel`, `duplex.tools.approval` | core NATS, with a durable flag in Redis | cancellation and approval decisions |

Guarantees and where they live:

| Guarantee | Mechanism |
|---|---|
| A stale result is never spoken | Refining a request bumps `task_version` on the same `task_id`. The coordinator applies an event only if its version is current; a late result is recorded as `task.superseded` and dropped. |
| Idempotency | Publishing uses `Nats-Msg-Id`. The worker claims `idempotency_key` in Redis and skips a request that already finished. The tool gateway keys executions so a side effect runs once. |
| Deadlines | Enforced by the worker (measured from request creation) and independently by the coordinator. Exactly one `task.failed` reaches the client. |
| Cancellation | Cooperative: a cancel message stops the run at the next await; a Redis flag covers a task not yet picked up; a grace timer closes it out if the worker never confirms. |
| Duplicates | The coordinator dedupes by `event_id`; the client SDK does too. |
| Bus outage | Publishing fails loudly: the task is marked failed and the user is told. Nothing is dropped silently. |

## Session events

Every event uses one envelope (`packages/event-contracts/duplex_contracts/envelope.py`) with a per-session monotonic `sequence`. `SessionEventLog` is the single owner of a session's stream: it validates the payload against the catalogue, assigns the sequence, sends to the client, and queues durable events for PostgreSQL. Partials, deltas and state pings are live-only. Audio never becomes an event: it travels as binary frames and is not stored.

A client that reconnects sends `last_sequence` and receives every durable event after it, then live events. The Python and TypeScript contracts are generated from the same pydantic models (`make schemas`).

## Interruption (spec §8.3)

Each response has a `response_id` and a session-wide increasing `generation_id`. When the user starts speaking over the agent:

1. the generation is invalidated first, so no further frame of that response is sent;
2. TTS for that response is cancelled and the response task is stopped;
3. `audio.output.cancelled` tells the client, which fades out and drops queued and in-flight frames of that generation;
4. the turn is stored as `interrupted` with only the text the user actually heard, using the client's playback position when it reports one.

Barge-in needs a longer run of speech than a normal turn start, so a cough does not cut the agent off.

## Application actions

`ActionRouter` is the only path from an agent to the client. An action is a registered name plus a payload that validates against that name's JSON Schema; roles are checked; consequential actions wait for the user; retries are deduplicated; every step is audited. The client SDK runs the handler the application registered for that name and reports the outcome. There is no handler that evaluates code. In the other direction the client sends page changes, selections, form edits and confirmations, which become task context.

## Models and the local-only rule

`models/registry.yaml` lists every model with its pinned revision, file checksums, licence fields, streaming mode and declared capabilities. `infra/config/platform.yaml` maps each hardware profile to model IDs and holds the deployment policy. `ModelGateway` resolves a profile, builds adapters and answers "can this mode run here, and if not, what is missing".

Inference cannot leave the deployment because of four independent things:

1. `PlatformConfig.validate_local_only` runs at start-up in every service and refuses a non-internal endpoint, a hosted adapter or a hosted fallback.
2. No hosted adapter exists in the codebase, and the factory refuses the `hosted:` prefix.
3. Model servers sit on a Docker network with `internal: true`: there is no route out.
4. Weights are mounted read-only, hub downloads are disabled in the images, and nothing downloads at start-up.

`make verify-egress` checks all four, including an outbound connection attempt from inside each running model container.

Capability labels are literal. Whisper is `adapter_chunked` (partials come from re-decoding a growing buffer) and Kokoro is `sentence_chunked`. Neither is called streaming. Speaker diarization is declared unsupported, so listener transcripts carry a session label only.

## Data

PostgreSQL is the source of truth (`packages/core/duplex_core/db/models.py`, migrations in `infra/migrations`). Every tenant table has `organization_id`, and every tenant query is built by `repo.scoped()`. Redis holds only coordination state: cancel flags, approvals, idempotency markers, rate limits and the voice-priority signal. Retrieval uses pgvector; each index records the embedding model and revision it was built with, and querying it with another model is refused.

## Observability

Structured JSON logs with redaction on by default (no audio, no secrets, transcript text replaced by its length). Prometheus metrics at `/metrics` for the latencies in spec §8.4. OpenTelemetry spans per reply and per task; the trace context crosses the bus so one trace covers both agents. An exporter is attached only for an internal collector.

## Deferred

Not built, by decision: LiveKit/WebRTC transport, telephony, a real native speech-to-speech model, Qwen3-ASR and Qwen3-TTS adapters, speaker diarization, Kubernetes manifests (one example network policy is included), billing, SSO and role management UI, webhooks, audio recording, Langfuse.

Built but not exercised on real hardware: the two GPU profiles. See `docs/deployment.md`.
