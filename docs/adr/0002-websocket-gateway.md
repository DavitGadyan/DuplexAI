# ADR 0002: Own WebSocket gateway instead of LiveKit

**Status:** accepted · 2026-12-08

## Context
The spec recommends LiveKit for WebRTC and allows "the platform's own WebSocket gateway" (§22.10). The first release targets a browser on the same network as the server.

## Decision
One WebSocket per session carries JSON events as text frames and PCM16 audio as binary frames (`docs/protocol.md`). Echo cancellation and noise suppression come from the browser's `getUserMedia` constraints.

## Why
- Events and audio share one ordered channel, so "cancelled" always arrives before any audio of the next response. That ordering is what makes client-side stale-frame rejection simple and exact.
- No media server to deploy, and nothing that could be mistaken for a hosted dependency.

## Cost
- TCP, not UDP: on a lossy network audio stalls instead of degrading. Acceptable on a LAN or a good connection, not for mobile networks.
- Raw PCM, no Opus: about 256 kbit/s up and 384 kbit/s down.
- No SFU, so no multi-party rooms.

## Revisit when
Sessions run over the public internet or on mobile. Add a WebRTC transport behind the same `Transport` port; the session code does not change.
