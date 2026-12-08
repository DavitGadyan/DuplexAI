# ADR 0003: NATS JetStream for the task bus, Redis for coordination

**Status:** accepted · 2026-12-08

## Context
The spec allows NATS or Redis Streams. The task protocol needs durable delivery with acknowledgements, redelivery after a worker crash, and publish deduplication.

## Decision
JetStream carries task requests (work-queue stream, explicit ack, `max_deliver`) and task events (one subject per session). Cancellation and approval decisions go over core NATS for speed, with a flag in Redis so a worker that was not listening still sees them. Redis also holds idempotency markers, rate limits and the voice-priority signal.

## Why
- Work-queue retention, ack wait, in-progress heartbeats and `Nats-Msg-Id` deduplication are built in. With Redis Streams each would be application code.
- One small binary with file storage; no cluster needed for a single node.

## Cost
- Two infrastructure services (NATS and Redis) instead of one.
- Exactly-once is not claimed. Delivery is at-least-once, and consumers dedupe by `event_id` and `idempotency_key`.

## Notes
`InMemoryBus` implements the same interface for unit tests, including redelivery and dedupe.
