#!/usr/bin/env bash
# Development helper: docker compose with the project files for a profile.
#   scripts/dc.sh mock up -d api        scripts/dc.sh cpu-dev --profile models ps
# Set DUPLEX_DEV=1 to run services from the working tree (compose.dev.yaml).
set -euo pipefail
cd "$(dirname "$0")/.."
profile="${1:?usage: scripts/dc.sh <profile> <compose args...>}"; shift
files=(-f infra/docker/compose.yaml)
[[ "${DUPLEX_DEV:-0}" == "1" ]] && files+=(-f infra/docker/compose.dev.yaml)
[[ "$profile" == gpu-* ]] && files+=(-f "infra/docker/${DUPLEX_GPU_OVERRIDE:-compose.gpu.yaml}")
exec docker compose "${files[@]}" --env-file .env --env-file "infra/docker/profiles/${profile}.env" "$@"
