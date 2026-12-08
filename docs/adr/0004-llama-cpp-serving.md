# ADR 0004: llama.cpp server for all language, embedding and reranking models

**Status:** accepted · 2026-12-08

## Context
The spec names vLLM or SGLang for GPU serving and llama.cpp for "developer workstation deployment" (§22.4). The build machine has no GPU. The target machine has one RTX 4090, which is the spec's "developer workstation: one GPU, low concurrency, quantized reasoning model" profile (§22.5).

## Decision
Serve the voice model, the reasoning model, embeddings and the reranker with the llama.cpp server image, CPU build on the build machine and CUDA build on the GPU host. Image tags are pinned to one build number.

## Why
- The runtime that is tested is the runtime that ships. Only the image tag, `--n-gpu-layers` and the model files differ between profiles.
- GGUF quantizations let two language models, speech-to-text and retrieval share one 16 or 24 GB card.
- JSON-schema-constrained output is built in, which the Voice Agent's routing and the Reasoning Agent's result both depend on.

## Cost
- Lower throughput than vLLM under many concurrent requests: no continuous batching across requests in the same way.
- Community GGUF conversions are used for BGE-M3 and the reranker; they are pinned and checksummed, and noted as conversions in the registry.

## Revisit when
Concurrency grows past a handful of sessions per GPU. The LLM adapter speaks the OpenAI-compatible wire format, so moving to vLLM is an endpoint change plus a check that its guided-decoding option accepts the same schemas.
