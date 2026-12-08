# ADR 0001: Custom asyncio voice pipeline instead of Pipecat

**Status:** accepted · 2026-12-08

## Context
The spec recommends Pipecat and allows "a small custom asyncio pipeline" (§22.10). The hard requirements are in interruption handling: generation IDs that reject stale audio, an interrupted turn stored with only what was heard, and a foreground agent that never blocks on background work.

## Decision
Write the pipeline directly: `VoiceSession` plus `TurnDetector`, `GenerationTracker`, `SentenceSplitter` and adapters with small interfaces.

## Why
- Cancellation and generation bookkeeping are the core of the product. Owning them is simpler than adapting a framework's frame model to them.
- Every piece is testable in-process with mock adapters. The whole delegation loop runs in the unit suite without a container.
- One less large dependency whose release cadence the platform would inherit.

## Cost
- No reuse of Pipecat's transports or provider integrations. Each new model runtime needs an adapter written here.
- Features Pipecat has and this does not: smart turn detection models, audio mixing, a telephony serializer.

## Revisit when
A second transport (WebRTC, telephony) or many more providers are needed. The `Transport` port and the adapter interfaces are the seam.
