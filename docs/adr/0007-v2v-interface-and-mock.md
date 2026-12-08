# ADR 0007: Native speech-to-speech as an interface plus a labelled mock

**Status:** accepted · 2026-12-08

## Context
The spec lists a native speech-to-speech provider as a deliverable (§21.4) and also says to add it only after the cascaded pipeline and the delegation loop are stable (§22.10). No candidate model runs in real time on the CPU-only build machine.

## Decision
Ship the `V2VProvider` interface, the capability model, a session class that normalizes provider output (`NativeV2VSession`), and `MockV2V`. The mock is disabled in the registry, flagged `is_mock`, and badged in the console. Requesting `native_v2v` when no local model is enabled returns `mode_unavailable` with the missing capability named, or falls back to the agent's configured local mode and says so in the response and in `session.created`.

## What this is not
A speech-to-speech integration. The mock emits a tone and a fixed transcript. It exists so mode selection, capability checks, fallback, barge-in and the tool-call refusal path are tested.

## Next step
Kyutai Moshi is the natural first real adapter on the RTX 4090 host (weights are CC-BY-4.0 on the model card; licence terms need a human review before use). It must keep the Reasoning Agent separate and send any tool request through the tool gateway.
