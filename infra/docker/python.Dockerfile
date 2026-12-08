# One Dockerfile for every Python service. EXTRAS selects the dependency set:
#
#   app  (api, reasoning-agent, event-worker)   EXTRAS="vad reasoning"
#   stt                                          EXTRAS="stt"        (+ stt-gpu on a CUDA host)
#   tts                                          EXTRAS="tts"
#
# Images contain code and dependencies only. Model weights are mounted read-only
# at /models and are never downloaded at build time or at start-up.

FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    # No runtime downloads and no telemetry from any library that honours these.
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    DO_NOT_TRACK=1 \
    DUPLEX_MODELS_PATH=/models

WORKDIR /app

ARG EXTRAS=""
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project $(for e in $EXTRAS; do printf -- "--extra %s " "$e"; done)

# cuDNN / cuBLAS wheels (stt-gpu extra) are found through LD_LIBRARY_PATH. Harmless when absent.
ENV LD_LIBRARY_PATH=/opt/venv/lib/python3.12/site-packages/nvidia/cublas/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cudnn/lib

COPY packages packages
COPY services services
COPY infra/config infra/config
COPY infra/migrations infra/migrations
COPY alembic.ini ./
COPY models/registry.yaml models/registry.yaml
COPY models/evaluation models/evaluation
COPY scripts scripts
COPY demo demo
COPY examples examples

ENV PYTHONPATH=/app/packages/core:/app/packages/event-contracts:/app/packages/agent-contracts:/app/packages/model-adapters:/app/packages/python-sdk:/app/services/api:/app/services/session-manager:/app/services/realtime-gateway:/app/services/voice-agent:/app/services/reasoning-agent:/app/services/model-gateway:/app/services/tool-gateway:/app/services/event-worker:/app/services/stt-server:/app/services/tts-server:/app \
    DUPLEX_CONFIG=/app/infra/config/platform.yaml \
    DUPLEX_REGISTRY=/app/models/registry.yaml

RUN useradd --system --uid 10001 --home /app duplex && chown -R duplex /app
USER duplex
