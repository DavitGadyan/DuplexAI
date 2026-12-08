# Deployment

Everything runs from `infra/docker/compose.yaml`. Three ways to run it:

| | Models | Use it for |
|---|---|---|
| `make up-mock` | in-process mock adapters | tests, UI work, a first look. No weights needed. |
| `make up PROFILE=cpu-dev` | small quantized models on CPU | checking the real pipeline end to end on a workstation. Slow. |
| `make up-gpu PROFILE=gpu-24g` (or `gpu-16g`) | larger models on one NVIDIA GPU | the intended way to use it. **Not yet run by the project.** |

## Prerequisites

- Docker Engine with the Compose plugin (v2.17 or newer).
- `uv` (Python 3.12) and `pnpm` with Node 22 on the host, for scripts, tests and the web dev server. On a fresh checkout run `uv sync --extra dev --extra reasoning` and `pnpm install` once.
- For a GPU profile: an NVIDIA driver and the NVIDIA Container Toolkit.
- Disk for weights: 5.3 GB for `cpu-dev`, about 12 GB for `gpu-16g`, about 15 GB for `gpu-24g`. Images come on top.

`make doctor` checks these and recommends a profile.

## First run

```bash
make init                                    # writes .env with generated secrets
make doctor                                  # hardware probe
make setup-models PROFILE=cpu-dev            # shows models, sizes and licences; downloads nothing
make setup-models PROFILE=cpu-dev ACCEPT=1   # downloads and verifies checksums
make up PROFILE=cpu-dev                      # builds images, starts everything, waits for health
make seed PROFILE=cpu-dev                    # demo organisation, agent, tools, corpus; writes keys to .env
make web-dev                                 # web app on http://127.0.0.1:3100 (or `make web` for the container)
make verify-egress                           # proves inference has no route out
```

For a look without any model: `make init && make up-mock && make seed PROFILE=mock && make web-dev`.

Changing the embedding model (for example moving from `mock` to a real profile) needs `make seed PROFILE=<profile>` again: it builds a new index version for the new model.

## On the Ubuntu RTX 4090 host

The full handover for that host, with the prerequisite install commands, checks and troubleshooting, is in [`integrate.md`](../integrate.md). In short:

```bash
make doctor                                   # reports the GPU, its VRAM and the container runtime; recommends gpu-16g or gpu-24g
make setup-models PROFILE=gpu-24g ACCEPT=1
make up-gpu PROFILE=gpu-24g
make seed PROFILE=gpu-24g
make benchmark PROFILE=gpu-24g                # first real numbers for this profile
make evaluate && make e2e
```

What to expect to have to adjust, because none of this has run on a GPU yet:

- **VRAM.** `gpu-24g` loads Qwen3-4B, Qwen3-14B, Whisper large-v3-turbo, BGE-M3 and the reranker on one card. Their files add up to about 14.5 GB; context buffers come on top. If it does not fit, use `gpu-16g` (Qwen3.5-4B voice and Qwen3.5-9B reasoning with flash attention and an 8-bit KV cache, retrieval models on CPU) or lower `REASONING_LLM_CTX` in the profile file.
- **CUDA libraries for speech to text.** The `stt` image installs `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` wheels and puts them on `LD_LIBRARY_PATH`. If CTranslate2 cannot load them, the `stt` health endpoint says so; set `STT_DEVICE=cpu` in the profile file as a stopgap.
- **Text to speech runs on CPU** in every profile (ONNX Runtime CPU provider). On a desktop CPU that should be several times faster than on the build laptop; it is not measured.
- **Tuning.** `profile_tuning` in `infra/config/platform.yaml` has overrides for `cpu-dev` only. The defaults (90 s task deadline, larger reasoning prompt) are what the GPU profiles use.
- **Remote access.** Ports bind to 127.0.0.1. To use the app from another machine put a TLS reverse proxy in front of ports 3100 and 8080: browsers only allow microphone access over HTTPS or on localhost. Set `DUPLEX_PUBLIC_WS_URL` and `DUPLEX_CORS_ORIGINS` to the public addresses.

## Measured on the build machine

Intel Core i5-1038NG7, 4 cores given to Docker, 16 GB RAM, no GPU, profile `cpu-dev`, 2026-12-08. From `make benchmark` (`models/evaluation/results-cpu-dev.json`).

| Component | Metric | P50 | P95 |
|---|---|---|---|
| Speech to text (Whisper base, int8) | final transcript after end of speech | 1.7 s | 5.6 s |
| Voice model (Qwen3-1.7B Q8) | route decided | 1.3 s | 5.0 s |
| | first speakable text | 1.8 s | 5.3 s |
| Text to speech (Kokoro fp32) | first audio for a sentence | 2.9 s | 3.5 s |
| | real-time factor | 0.76 | 1.5 |
| Reasoning model (Qwen3-4B Q4_K_M) | generation speed | about 5 tokens/s | |
| Embeddings (BGE-M3) | batch of 8 | 12 s | 12.7 s |
| Reranker | 8 documents | 4.2 s | 8.4 s |

End to end on this machine, a spoken reply started 7 to 12 s after the user stopped talking, and a delegated research task took 2 to 3 minutes. The spec's targets (under 1.5 s to first audio) are not met on this CPU and were not expected to be. Whether the GPU profile meets them is unknown until it is measured.

Model servers take several minutes to become healthy on macOS because weights are read through Docker Desktop's file sharing. On Linux the files are read directly.

## Operations

| Task | Command |
|---|---|
| Status | `make ps`, `GET /readyz`, `GET /v1/providers/health` |
| Logs | `make logs` |
| Metrics and dashboards | `make observability`, then Prometheus on 9090 and Grafana on 3200 |
| Traces | set `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces` in `.env` and restart. The collector logs them; add a trace store to keep them. |
| Rotate API keys | `make seed ROTATE=1` |
| Delete a session and its history | `DELETE /v1/sessions/{id}` |
| Retention | `projects.retention_days` (default 30); the event worker deletes older ended sessions hourly |
| Stop | `make down` (keeps data), `make clean` (deletes volumes) |

## Configuration reference

- `.env`: secrets, ports, the active profile. Created by `make init`. Never commit it.
- `infra/config/platform.yaml`: deployment policy, internal endpoints, profile → model mapping, voice, task, reasoning and session tuning.
- `infra/docker/profiles/<profile>.env`: model files, devices and thread counts for the model containers.
- `models/registry.yaml`: every model, its pinned revision, checksums, licence fields and capabilities.

The policy block in `platform.yaml` must stay as it is for a local-only deployment:

```yaml
deployment:
  mode: self_hosted
  external_model_apis: false
  runtime_model_downloads: false
  external_telemetry: false
  hosted_fallbacks: false
```

Services refuse to start if an inference endpoint is not an internal host, a profile names a hosted adapter, or `hosted_fallbacks` is true while `external_model_apis` is false.
