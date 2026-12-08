# ADR 0006: Modular monolith with separate worker and model processes

**Status:** accepted · 2026-12-08

## Decision
The REST API, session manager, realtime gateway and Voice Agent run in one `api` process. The Reasoning Agent, the event worker and every model server are separate processes. Each logical service is its own Python package under `services/` or `packages/`.

## Why
- Audio frames go from the socket to the pipeline in-process, with no bus hop. The spec asks for under 50 ms of gateway overhead and forbids putting audio on the durable bus.
- The spec requires the two agents and model serving to be separate, and they are.
- Small enough to run on one machine (spec §21.2 rule 13).

## Cost
- One `api` process owns a live session. Scaling out needs session affinity. A process restart drops live audio; the session can be rejoined and its history replayed, but in-memory task tracking for running tasks is lost and the event worker closes those tasks at their deadline.

## State ownership
One owner per kind of state: the session's `SessionEventLog` for its event stream, its `TaskCoordinator` for task state, the tool gateway for tool executions and audit rows.
