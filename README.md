# DuplexAI

Self-hosted, real-time voice and agent orchestration. A user talks to a fast **Voice Agent**. When a request needs documents, data or several steps, the Voice Agent hands it to a separate **Reasoning Agent**, keeps the conversation going, and speaks the result when it arrives. The agent and the application exchange typed events both ways: the agent can update the page, and the page tells the agent what the user is looking at.

All inference runs on locally hosted, open-weight models. There is no hosted model API anywhere in the default system, and `make verify-egress` proves the model servers have no route out.

Built from `spec.md`. Start with `docs/architecture.md`; `docs/implementation-plan.md` says what is verified and what is not.

## What is here

| | |
|---|---|
| Voice pipeline | Silero VAD → faster-whisper → Qwen3 dialogue model → Kokoro, with endpointing, barge-in and stale-audio rejection |
| Two agents | Voice Agent in the API process; Reasoning Agent (LangGraph) as a separate worker; tasks over NATS JetStream with versions, deadlines, cancellation and idempotency |
| Local RAG and tools | BGE-M3 embeddings, reranker, pgvector; a tool gateway with allowlists, schema validation, human approval and audit; an MCP client |
| Application protocol | Typed agent-to-app actions and app-to-agent events over one WebSocket |
| SDKs | `@duplexai/voice-sdk` (browser), `@duplexai/react` (hooks), `duplexai` (Python) |
| Web app | Example analyst workspace the agent can drive, listener mode, and a console for sessions, tasks, agents, models, tools and evaluations |
| Modes | cascaded, hybrid, listener. Native speech-to-speech is an interface with a labelled mock and a fallback, not a model |

## Quick start

Without any model, using mock adapters:

```bash
make init
make up-mock
make seed PROFILE=mock
make web-dev          # http://127.0.0.1:3100
```

With real local models on a CPU workstation (5.3 GB of weights, slow):

```bash
make init && make doctor
make setup-models PROFILE=cpu-dev            # read the licences
make setup-models PROFILE=cpu-dev ACCEPT=1
make up PROFILE=cpu-dev && make seed PROFILE=cpu-dev
make web-dev
```

On an NVIDIA GPU host use `PROFILE=gpu-16g` or `gpu-24g` with `make up-gpu`. Those profiles have not been run yet: follow [`integrate.md`](integrate.md), the step-by-step handover for the Ubuntu GPU host.

In the app, start a session and try: "Compare the last three quarterly reports and explain why revenue declined." Then, while it works: "Focus on enterprise revenue." Then: "Schedule a revenue review with the finance leads on Friday at ten."

## Tests

```bash
make test-unit          # host, no containers: session logic with mock adapters
make test-integration   # against `make up-mock`: real WebSocket, PostgreSQL, Redis, NATS, two processes
make e2e                # against real models: spoken WAV fixtures in, audio out
pnpm -r test            # TypeScript SDK and React hooks
make verify-egress      # inference cannot leave the deployment
make benchmark          # latency of the running profile
make evaluate           # scripted scenarios
```

## Layout

```
apps/web                 example application and console (Next.js)
packages/event-contracts event, session, WebSocket and provider contracts (source of truth)
packages/agent-contracts task protocol between the two agents
packages/model-adapters  typed adapters: stt, tts, llm, embeddings, rerankers, vad, v2v
packages/core            config and local-only policy, database, bus, auth, telemetry
packages/js-sdk          browser SDK          packages/react-sdk   React hooks
packages/python-sdk      Python client and HTTP-agent helper
services/api             REST API and process composition
services/session-manager session lifecycle, event log, persistence
services/realtime-gateway WebSocket transport and live-session registry
services/voice-agent     Agent 1: turn-taking, speech, delegation, action router
services/reasoning-agent Agent 2: LangGraph workflow, RAG, worker
services/tool-gateway    tool registry, approval, audit, MCP
services/model-gateway   registry, profiles, capability checks, admission
services/event-worker    reaper, retention, post-session evaluation
services/stt-server, tts-server   local speech model servers
models/                  registry, lock file, evaluation sets
infra/                   compose, profiles, config, migrations, monitoring, network policy
scripts/                 setup, verification, benchmark, seed
```

## Honest limits

- Measured only on a 4-core laptop CPU, where a spoken reply starts 7 to 12 s after the user stops talking. The GPU profiles are untested configuration.
- The small CPU models make mistakes. In one verified run the reasoning model attributed first-to-second-quarter figures to the third quarter while citing the right documents. Results are shown with their sources for that reason.
- The transport is WebSocket with raw PCM, suited to a LAN or a good connection. There is no WebRTC, telephony, recording or diarization.
- Licence fields come from upstream model cards. Nothing here has had a legal review, and nothing claims compliance with any standard.
