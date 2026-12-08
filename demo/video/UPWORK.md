# Upwork portfolio entry: DuplexAI

## Project title (66 characters)

Private Real-Time Voice AI Agent on One GPU: No Cloud, Sub-1 s Reply

## Short description

I built DuplexAI, a self-hosted voice assistant that holds a natural spoken conversation and hands slower research to a second AI agent in the background. You keep talking while it reads the company reports, then it comes back with a spoken summary and the sources it used. It runs entirely on one laptop GPU (RTX 4090, 16 GB): speech recognition, two language models, retrieval and speech synthesis are all local. No external AI service is called, and the model containers have no route to the internet.

Stack: Python (FastAPI, asyncio, NATS, PostgreSQL, Redis), Next.js and TypeScript web app with a WebSocket realtime protocol, llama.cpp (Qwen3.5-4B voice model, Qwen3.5-9B reasoning model), faster-whisper large-v3-turbo, Kokoro TTS, BGE-M3 retrieval with a reranker, Docker Compose.

## Measurable results

All of these were measured on 2026-12-08 on an RTX 4090 Laptop GPU (16 GB), with the project's own benchmark, end-to-end and evaluation suites:

- **0.65 s from the end of the user's speech to the first spoken reply** in the recorded demo (0.86 s in the automated end-to-end test). The project's target was 1.5 s.
- **Speech recognised in 142 ms** (median time to the final transcript), running 25× faster than real time.
- **14 of 14 routing decisions correct.** The voice agent decided correctly when to answer, delegate, navigate the UI, update or cancel a task, or ask for clarification.
- **A 3-report financial analysis in 11–17 s** (research-agent run time: 10.8–16.9 s over 14 runs, median 14.8 s) with 4 cited sources, while the conversation continued. On the earlier CPU-only build the same task took 3–4 minutes.
- **End-to-end test suite runs about 7× faster:** 53.6 s on the GPU against 6 min 37 s on the CPU-only build.
- **20 of 21 evaluation checks passed.** Delegation accuracy, task completion and structured-output validity were each 100%.
- **No external AI calls, verified:** 31 of 31 network-isolation checks passed. The model containers have no route to the internet.
- **Fits in 16 GB:** five GPU models at a peak of 14.5 GB of VRAM, after upgrading to the newer Qwen3.5 model generation.

## Videos

- **Product tour:** `demo/tour/duplexai-product-tour.mp4`, 2:15, 1080p, burned-in subtitles and on-screen captions (an upload `.srt` is in `captions/`).
  - It covers the workspace, scheduling a review by voice with the approval dialog, voice navigation to Reports, a delegated 3-report analysis with citations, then the Tasks and Evaluations pages.
- **Short cut:** `demo/video/duplexai-demo.mp4`, 1:09, 1080p, burned-in subtitles.
  - It shows the greeting and the delegated report comparison. It was recorded before the UI redesign, so it shows the earlier, text-heavier UI.

Both are live, unedited sessions in the real web app, in real time.
