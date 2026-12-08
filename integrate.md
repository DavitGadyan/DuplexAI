# Run DuplexAI with real models on the Ubuntu RTX 4090 host

This file is the handover from the build machine (an Intel Mac with no GPU) to
the Ubuntu host that has the GPU. It tells you how to install the prerequisites,
download the models, start the stack, check it, and what to send back.

Written 2026-12-08. Longer background is in `docs/deployment.md` and
`docs/architecture.md`.

## 1. Read this first

- **The GPU profiles have never been run.** All code was built and tested on a
  Mac with CPU models. The GPU profiles use the same code and the same runtimes,
  with larger models and a Compose override that gives the model containers the
  GPU. Their first real run is the one you do with this file. Expect to adjust
  one or two settings (section 9).
- **Inference is local only.** No hosted model API is called. The host needs
  internet for three things only: to install packages, to pull and build
  container images, and to download model weights once. At run time the model
  containers have no route out.
- **Do not copy secrets or weights from the Mac.** `.env`, `.duplex-seed.json`
  and `models/weights/` are not in git on purpose. You create new ones on this
  host (steps 4 and 5).
- **Every `make` command needs the profile.** Set it once per shell:

  ```bash
  export PROFILE=gpu-24g     # or gpu-16g, see section 3
  ```

  The commands below assume this is set.

## 2. Get the code onto the host

On 2026-12-08 the work was not committed or pushed: the GitHub repository
(`https://github.com/DavitGadyan/DuplexAI.git`) had only the first commit. Use
one of these two ways.

**A. Through git (preferred).** Commit and push on the Mac, then on Ubuntu:

```bash
git clone https://github.com/DavitGadyan/DuplexAI.git
cd DuplexAI
```

**B. Direct copy.** From the Mac, without secrets, weights or build output:

```bash
rsync -av --exclude .git --exclude .env --exclude .duplex-seed.json \
  --exclude models/weights --exclude node_modules --exclude .venv \
  --exclude .next --exclude .playwright-mcp \
  ~/Desktop/Github/DuplexAI/  USER@UBUNTU_HOST:~/DuplexAI/
```

## 3. Choose the profile

Check the VRAM first: `nvidia-smi --query-gpu=name,memory.total --format=csv`.

| | `gpu-24g` | `gpu-16g` |
|---|---|---|
| For | 24 GB VRAM (desktop RTX 4090) | 16 GB VRAM (laptop RTX 4090) |
| Voice model | Qwen3-4B Q5_K_M (2.9 GB) | Qwen3.5-4B Q5_K_M (3.1 GB) |
| Reasoning model | Qwen3-14B Q4_K_M (9.0 GB) | Qwen3.5-9B Q5_K_M (6.6 GB) |
| Speech to text | faster-whisper large-v3-turbo, float16, on GPU (1.6 GB) | same |
| Embeddings, reranker | BGE-M3, bge-reranker-v2-m3 on GPU (0.4 GB each) | same models on CPU |
| Text to speech | Kokoro-82M ONNX on CPU | same |
| Voice activity detection | Silero on CPU | same |
| Weights to download | 14.7 GB | 11.7 GB |

The sizes are file sizes. VRAM use is higher: each model also needs context
buffers. `gpu-24g` is expected to fit in 24 GB, but that is not measured.

`make doctor` (step 4) reads the VRAM and names the profile for you.

## 4. Install the host prerequisites

Needed: an NVIDIA driver, Docker Engine with the Compose plugin (v2.17 or
newer), the NVIDIA Container Toolkit, `make`, `git`, `uv`, and Node 22 with
`pnpm`. About 30 GB of free disk for weights and images.

These are the vendors' standard install commands. If one fails, use the linked
page: the vendors change them from time to time.

```bash
# Base tools
sudo apt-get update && sudo apt-get install -y make git curl ca-certificates

# NVIDIA driver: skip if `nvidia-smi` already shows the GPU.
sudo ubuntu-drivers install && sudo reboot

# Docker Engine + Compose plugin  (https://docs.docker.com/engine/install/ubuntu/)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER" && newgrp docker

# NVIDIA Container Toolkit
# (https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker

# uv (it installs Python 3.12 itself)  (https://docs.astral.sh/uv/)
curl -LsSf https://astral.sh/uv/install.sh | sh && source ~/.bashrc

# Node 22 + pnpm  (https://github.com/nodesource/distributions)
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs && sudo corepack enable
```

Check that a container can see the GPU. This must print the same table as
`nvidia-smi` on the host:

```bash
docker run --rm --gpus all ubuntu nvidia-smi
```

Then, in the repository:

```bash
uv sync --extra dev --extra reasoning   # Python environment for the scripts and tests
pnpm install                             # web app and SDK packages
make init                                # writes .env with new generated secrets
make doctor                              # host check; prints the recommended profile
```

`make doctor` must show `ok` for `docker engine`, `docker compose`, the GPU
and `nvidia container runtime`. A `FAIL` line says what is missing.

## 5. Download the models

```bash
make setup-models                 # lists models, sizes and licences; downloads nothing
make setup-models ACCEPT=1        # downloads from Hugging Face and checks every checksum
make verify-models                # optional: re-check the files later
```

- The first command is there so that you read the licences before you accept
  them. All models in the GPU profiles are Apache-2.0 or MIT.
- Revisions and SHA-256 checksums are pinned in `models/registry.yaml`. A file
  that does not match is rejected.
- Weights go to `models/weights/`. To keep them on another disk, set an
  absolute path in `.env`: `DUPLEX_MODELS_DIR=/srv/duplex/models`, and pass
  `--dest` with the same path:
  `uv run python scripts/setup_models.py --profile $PROFILE --dest /srv/duplex/models --accept-licenses`.
- A download that stops can be started again with the same command.

## 6. Start the stack

```bash
make up-gpu            # builds images, starts everything, waits until healthy
make seed              # demo organisation, agent, tools; ingests the demo reports
make ps                # all containers must be "healthy" or "Up"
```

- The first `make up-gpu` builds the images and pulls the CUDA build of
  llama.cpp. This takes several minutes.
- `make seed` writes the API key, project ID and agent ID into `.env` and into
  `.duplex-seed.json`. Run it again after you change the profile: the search
  index is built per embedding model.
- Use `make up-gpu` each time you start the stack on this host. Plain `make up`
  starts the same containers without the GPU.

Start the web app:

```bash
make web               # container, http://127.0.0.1:3100
# or, with hot reload for development:
make web-dev
```

What runs, and where:

| Service | Address | Notes |
|---|---|---|
| Web app | `http://127.0.0.1:3100` | workspace, conversation, reports, listener, console |
| API and WebSocket | `http://127.0.0.1:8080` | REST under `/v1`, realtime at `/v1/realtime` |
| Prometheus, Grafana | `9090`, `3200` | only after `make observability` |
| Model servers, PostgreSQL, Redis, NATS | not published | private Docker networks only |

All published ports bind to `127.0.0.1`.

## 7. Check that it works

Run these in order. Stop at the first failure and see section 9.

```bash
curl -s http://127.0.0.1:8080/readyz                 # 1. API is ready
watch -n 2 nvidia-smi                                # 2. in a second terminal: VRAM while the next steps run
make verify-egress                                   # 3. inference has no route out (31 checks on the Mac)
make benchmark | tee benchmark-$PROFILE.txt          # 4. first real latency numbers for this GPU
make e2e                                             # 5. spoken question, spoken barge-in, delegated research task
make evaluate                                        # 6. five scripted dialogue scenarios
```

What to expect:

- **Step 2.** `nvidia-smi` must list `llama-server` processes and a Python
  process (speech to text). If it lists none, the containers run on CPU: start
  the stack with `make up-gpu`, not `make up`.
- **Step 4.** The targets from the specification are: first audio less than
  1.5 s after the user stops talking, and a short acknowledgement before any
  long task. On the Mac CPU the same pipeline needed 7 to 12 s, and a delegated
  task needed 3 to 4 minutes. These GPU numbers do not exist yet. You make them.
- **Step 5.** Three tests. On the Mac they passed in 6 min 37 s; on the GPU they
  must be much faster.
- **Step 6.** On mock models all 21 checks pass. With real models, a routing or
  citation check can fail because of model quality. That is a finding, not a
  broken install.

Then use it in the browser on the host: open `http://127.0.0.1:3100`, select
**Start session**, allow the microphone and speak. Good first requests:

- "Hello." (a direct answer from the voice agent)
- "Compare the last three quarterly reports and explain why revenue declined."
  (delegated to the reasoning agent; you can keep talking while it works)
- "Go to the reports page." (the agent drives the user interface)

The microphone path in a browser was not tested on the Mac. Only typed input
and audio files sent over the WebSocket were tested. Tell me what happens.

## 8. Use it from another machine

Browsers allow the microphone only on `localhost` or over HTTPS. So the address
you open matters.

**SSH tunnel (simplest, no configuration change).** On the Mac:

```bash
ssh -N -L 3100:127.0.0.1:3100 -L 8080:127.0.0.1:8080 USER@UBUNTU_HOST
```

Then open `http://localhost:3100` on the Mac. The browser sees `localhost`, so
the microphone works.

**Reverse proxy with TLS (for other people on the network).** Put a proxy such
as Caddy or nginx on the Ubuntu host. Send `/v1/` (with WebSocket upgrade) to
`127.0.0.1:8080` and all other paths to `127.0.0.1:3100`. Then set these two
values in `.env` and run `make up-gpu` again:

```bash
DUPLEX_PUBLIC_WS_URL=wss://duplex.example.internal/v1/realtime
DUPLEX_CORS_ORIGINS=https://duplex.example.internal
```

Do not change the port bindings to `0.0.0.0`: the API would then be reachable
without TLS.

## 9. If something does not work

| What you see | Cause | What to do |
|---|---|---|
| `could not select device driver "nvidia"` | NVIDIA Container Toolkit missing or Docker not restarted | Do the toolkit step in section 4 again, then `sudo systemctl restart docker` |
| GPU container stays `Created`; `failed to fulfil mount request: open /usr/bin/nvidia-...: no such file or directory` | Docker is the snap: the CDI spec in `/run/cdi` has host paths the snap daemon cannot see | Use the snap's `nvidia` runtime: `export DUPLEX_GPU_OVERRIDE=compose.gpu-runtime.yaml`, then `make up-gpu`. Check first: `docker run --rm --runtime nvidia -e NVIDIA_VISIBLE_DEVICES=all ubuntu nvidia-smi -L` |
| `llm-reasoning` or `llm-voice` restarts; log says out of memory | Models do not fit in VRAM | In `infra/docker/profiles/$PROFILE.env` lower `REASONING_LLM_CTX` from 16384 to 8192. If it still fails, use `gpu-16g` |
| `gpu-16g` also does not fit | Another process uses VRAM, or less than 16 GB | Check `nvidia-smi`. Set `EMBEDDINGS_GPU_LAYERS=0` (already 0 in `gpu-16g`) and lower `VOICE_LLM_CTX` to 4096 |
| `stt` is unhealthy; log names `libcublas` or `libcudnn` | CTranslate2 cannot load the CUDA libraries | Stopgap: in the profile file set `STT_DEVICE=cpu` and `STT_COMPUTE_TYPE=int8`, then `make up-gpu`. Send me the log |
| A model container says the model file is missing | Weights not downloaded for this profile, or stored elsewhere | `make verify-models`. If you moved the weights, `DUPLEX_MODELS_DIR` in `.env` must be an absolute path |
| Document search fails with `index_mismatch` | The search index was built with another embedding model | `make seed` |
| WebSocket closes with code `4429` | The limit of live sessions is reached (4 for each organisation, 8 in total) | End a session, or raise `sessions.max_sessions_per_org` in `infra/config/platform.yaml` |
| The web app shows an API error after a new `make seed` | The web container has the old API key | `make web` again |
| A service refuses to start and names `external_model_apis` or a host | The local-only policy rejected a setting | Do not turn the policy off. Use internal host names for all model endpoints |
| Port 3100 or 8080 is in use | Another program has the port | Set `DUPLEX_WEB_PORT` or `DUPLEX_API_PORT` in `.env` |

Useful commands:

```bash
make logs                                            # API, reasoning agent, event worker
docker logs --tail 80 duplexai-llm-reasoning-1       # one model server
curl -s http://127.0.0.1:8080/readyz
make down                                            # stop; data is kept
make clean                                           # stop and delete the database and bus volumes
```

## 10. Settings you are likely to change

All in `infra/docker/profiles/<profile>.env` unless another file is named. Run
`make up-gpu` after a change.

| Setting | Meaning |
|---|---|
| `REASONING_LLM_CTX`, `VOICE_LLM_CTX` | Context length in tokens. The largest effect on VRAM |
| `LLM_GPU_LAYERS`, `EMBEDDINGS_GPU_LAYERS` | `999` puts all layers on the GPU; `0` keeps the model on CPU |
| `VOICE_LLM_PARALLEL` | Number of voice turns the voice model serves at the same time |
| `STT_DEVICE`, `STT_COMPUTE_TYPE`, `STT_BEAM_SIZE` | Speech-to-text device, precision and accuracy against speed |
| `TTS_THREADS` | CPU threads for speech output (it runs on CPU in every profile) |
| `tasks.default_deadline_ms` in `infra/config/platform.yaml` | Deadline for a delegated task. 90 s for the GPU profiles |
| `sessions.max_sessions_per_org`, `max_sessions_total` in the same file | Live-session limits |

`infra/config/platform.yaml` has a `profile_tuning` block with shorter prompts
and longer deadlines for `cpu-dev`. The GPU profiles have no such block and use
the defaults. If tasks pass their deadline on the GPU, add a block for your
profile there.

## 11. Rules that must stay in force

- Keep this policy block in `infra/config/platform.yaml` unchanged:

  ```yaml
  deployment:
    mode: self_hosted
    external_model_apis: false
    runtime_model_downloads: false
    external_telemetry: false
    hosted_fallbacks: false
  ```

- Do not put an API key for a hosted model provider in `.env`. Nothing reads one.
- Never commit `.env` or `.duplex-seed.json`. They hold the JWT secret, the
  database password and the API key. To get new keys: `make seed ROTATE=1`.
- `commercial_use_reviewed` is `false` for every model in `models/registry.yaml`.
  Only a person who has read the licence for your use may set it to `true`.
  `make licenses` checks that the registry matches the upstream licence fields.
  It cannot check Kokoro automatically; read that model card yourself.
- Native speech-to-speech has no real model. The only provider is a mock,
  labelled `MOCK` in the registry and in the user interface, and off by default.
  A session that asks for it falls back to the cascaded pipeline.
- The specification asks for no compliance certification, and none is claimed.

## 12. What to send back

After the first run, send these. With them the GPU profile can be marked as
verified and tuned.

1. The output of `make doctor`.
2. `benchmark-<profile>.txt` from step 4 of section 7.
3. Peak VRAM from `nvidia-smi` during `make benchmark` and during `make e2e`.
4. The result lines of `make e2e` and `make evaluate`.
5. What happened with the microphone in the browser: transcript shown, reply
   heard, interruption worked or not.
6. Each setting you had to change, and each error from section 9 that you met.

If you run Claude Code on the Ubuntu host, start it in the repository and give
it this file. It can do sections 4 to 7 and collect the items above.

## 13. Known limits

- First audio latency and task time on the GPU are not known until step 4 of
  section 7.
- Speech recognition accuracy was measured on synthetic speech only (word error
  rate 0.077 with the small CPU model).
- On the CPU profile the 4B reasoning model sometimes gave a figure to the wrong
  quarter. Answers cite their sources, so you can see it. The larger GPU models
  should do better; `make evaluate` shows if they do.
- Text to speech runs on CPU. On a desktop CPU it should be faster than real
  time; this is not measured.
- Speaker diarization is not supported. Listener mode labels all speech with
  one session-level speaker.
- Not built: telephony, WebRTC/LiveKit transport, Kubernetes manifests, billing,
  single sign-on. See `docs/architecture.md`.
- Trace export to the OpenTelemetry collector is not checked end to end.

## 14. Quick reference

```bash
export PROFILE=gpu-24g
make doctor
make init
make setup-models ACCEPT=1
make up-gpu
make seed
make web
make verify-egress
make benchmark | tee benchmark-$PROFILE.txt
make e2e
make evaluate
make down
```

| File | Purpose |
|---|---|
| `.env` | Secrets, ports, optional public addresses. Made by `make init` |
| `infra/docker/profiles/<profile>.env` | Model files, devices, context sizes, threads |
| `infra/docker/compose.yaml`, `compose.gpu.yaml` | Services; the GPU override |
| `infra/config/platform.yaml` | Policy, endpoints, profile-to-model mapping, tuning, limits |
| `models/registry.yaml` | Each model: pinned revision, checksums, licences, capabilities |
| `docs/deployment.md` | Operations: logs, metrics, retention, key rotation |
| `docs/implementation-plan.md` | What is verified and what is not |
| `docs/protocol.md` | WebSocket and event protocol |
