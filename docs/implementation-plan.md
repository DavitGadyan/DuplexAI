# Implementation plan and status

Status of each item against `spec.md`, as of 2026-12-08. "Verified" names the evidence. Anything without evidence is marked as such.

## Local-first MVP (spec §23.4)

| Requirement | Status | Verified by |
|---|---|---|
| A user can speak in a browser and get a spoken response | Built | Real models: `tests/realtime` streams a spoken WAV over the WebSocket and receives audio. Browser: session started and driven by typed input in Chromium. **The microphone path in a browser has not been exercised** (no Playwright fake-microphone test yet). |
| STT, dialogue and TTS run on local inference services | Built | `make verify-egress`: 31 checks including outbound probes from each model container |
| Voice Agent delegates to a separate Reasoning Agent | Built | unit, integration (separate processes over NATS), real models |
| The user can keep talking while the Reasoning Agent works | Built | unit and integration; real models: a reply arrived while the task was running |
| Reasoning Agent uses local RAG and authorised local tools | Built | real models: answer cited two retrieved reports; tool gateway tests; MCP glossary server discovered and registered |
| Voice Agent receives a structured result and speaks it | Built | real models |
| Interruption cancels or supersedes speech correctly | Built | unit (stale frames, heard-text truncation); real models with spoken barge-in |
| Task cancellation and stale-result handling | Built | unit and integration |
| Multiple concurrent sessions within hardware limits | Built: limits enforced when a session is created and again when it joins | integration (5th join refused with close code 4429; 7 simultaneous joins admit exactly 4); `make load` on the mock profile. **Not run with real models.** |
| Runs with outbound inference access disabled | Built | `make verify-egress` on the running stack |
| Tests verify no external inference calls | Built | `tests/unit/test_policy.py`, `scripts/verify_no_external_inference.py` |
| Model revisions and licences recorded | Built | `models/registry.yaml`, `registry.lock.json`; `make licenses` |

## Spec §20 acceptance criteria

| Criterion | Status |
|---|---|
| Start and end a browser voice session | Verified in Chromium (typed input) |
| Audio streams in both directions | Verified over WebSocket with real models; browser microphone not exercised |
| Partial and final transcripts | Verified. Short utterances finish before the first partial on the CPU profile |
| Agent speech can be interrupted; cancelled audio cannot play later | Verified (unit, real models, SDK tests) |
| Provider errors are visible and recoverable | Verified (unit: STT and TTS outage) |
| Existing HTTP or LangGraph agent can be integrated | LangGraph: verified. HTTP agent: verified by `tests/unit/test_http_agent.py` (the example agent is served on a local port and a task is delegated to it through the worker). Not run inside the compose stack. |
| Foreground responsive during background tasks | Verified |
| Tasks have IDs, states, cancellation, deadlines | Verified |
| Stale results are not presented as current | Verified |
| Tool calls are authorised and audited | Verified |
| Agent emits typed UI actions; client sends app events | Verified (integration; browser showed the result card) |
| Action schemas validated; consequential actions need confirmation | Verified (unit, integration) |
| React SDK cleans up subscriptions | Verified (`packages/react-sdk/test`) |
| Tenant isolation is tested | Verified (`tests/security`) |
| Provider secrets are protected | Local model servers have no secrets. API keys and tokens: verified |
| Session and task history is persisted | Verified |
| Traces connect voice, LLM, tools and background tasks | Trace context is propagated across the bus and stored on events. **Export to a collector has not been checked end to end.** |
| Load tests report P50/P95/P99 | Run on the mock profile only: 4 sessions x 6 turns, first text P50 122 ms / P95 243 ms, task acknowledgement P50 211 ms, no timeouts, no event-order violations. With 8 requested and a limit of 4 per organisation, 4 ran and 4 were refused. These numbers measure the platform, not model latency. |
| Retention and deletion controls work | Verified. Deletion: `tests/security`. Retention sweep: `tests/integration/test_retention.py` (a session past the window is deleted with its history, a recent one is kept, the deletion is audited). |

## Build order (spec §23.3) and what exists

1. **Local infrastructure**: compose with PostgreSQL, Redis, NATS, six model servers, health checks, private networks, model registry, setup and verification scripts, profiles. Done.
2. **Voice vertical slice**: browser capture SDK, WebSocket transport, Silero VAD, faster-whisper, dialogue adapter, Kokoro, endpointing, barge-in, latency metrics. Done.
3. **Two-agent delegation**: routing, Reasoning Agent worker, JetStream protocol, structured results, versions, cancellation, deadlines. Done.
4. **Local RAG and tools**: BGE-M3 embeddings, reranker, pgvector, ingestion, MCP client, allowlists, approval, audit. Done.
5. **Native speech-to-speech**: interface, capability checks, fallback, labelled mock. No real model (ADR 0007).
6. **Production readiness**: limits, no-egress verification, observability profile, evaluation runner. Partial: see the gaps below.

Also built: listener mode, TypeScript and React SDKs, Python SDK, the example application and console.

## Last full verification run (2026-12-08, Intel Mac, CPU only)

| Check | Result |
|---|---|
| `uv run pytest tests/unit` | 87 passed |
| `pytest tests/integration tests/security` (mock profile) | 25 passed |
| `pytest tests/realtime` (cpu-dev, real models) | 3 passed in 6 min 37 s; the delegated task took 255 s |
| `pnpm -r test` | JS SDK 12 passed, React SDK 6 passed |
| `make evaluate` (mock profile) | 5 of 5 scenarios, 21 of 21 checks. Not run with real models. |
| `make load` (mock profile) | see the load row above |
| `make verify-egress` | 31 of 31 (run before the last code changes; network configuration is unchanged since) |
| `make licenses` | registry matches upstream for 10 models; Kokoro is not checked automatically |
| Web production build | passes (built inside `web.Dockerfile`) |
| Design critique | two rounds against the template screenshots: `apps/web/verify/CRITIQUE.md`, `CRITIQUE-2.md` |

Known quality limit on `cpu-dev`: the 4B reasoning model sometimes attributes a figure to the wrong quarter. The answer cites its sources, so this is visible, but it is a reason to use the larger GPU model set.

## Open items

In rough order of value:

1. Run the GPU profile on the RTX 4090 host and record `make benchmark`.
2. Browser tests with a fake microphone (the WAV fixtures in `tests/fixtures/audio` are ready for it).
3. Run `make load` with real models on the GPU profile.
4. Check trace export to the collector end to end.
5. A labelled speech set for recognition accuracy; the current number is from synthetic speech.
6. A real native speech-to-speech adapter.
7. Licence review by a person: `make licenses` confirms the registry matches upstream, and `commercial_use_reviewed` stays `false` until someone signs off. The Kokoro licence is not checked automatically.

Deferred by decision: see `docs/architecture.md`.
