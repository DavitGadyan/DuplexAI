# DuplexAI developer commands. Run `make help`.

PROFILE ?= cpu-dev
COMPOSE_DIR := infra/docker
ENVFILES := --env-file .env --env-file $(COMPOSE_DIR)/profiles/$(PROFILE).env
DC := docker compose -f $(COMPOSE_DIR)/compose.yaml $(ENVFILES)
# compose.gpu-runtime.yaml uses the `nvidia` runtime instead of CDI device requests (Docker snap).
DUPLEX_GPU_OVERRIDE ?= compose.gpu.yaml
DC_GPU := docker compose -f $(COMPOSE_DIR)/compose.yaml -f $(COMPOSE_DIR)/$(DUPLEX_GPU_OVERRIDE) $(ENVFILES)
DC_MOCK := docker compose -f $(COMPOSE_DIR)/compose.yaml --env-file .env --env-file $(COMPOSE_DIR)/profiles/mock.env
RUN := $(DC) run --rm --no-deps
# Host-side Python. The extras are named so that a fresh checkout works without a separate `uv sync`.
UV := uv run --extra dev --extra reasoning

.PHONY: help init doctor web-dev setup-models verify-models licenses build up up-mock up-gpu web down logs ps migrate seed \
        test test-unit test-integration e2e benchmark evaluate load verify-egress openapi schemas lint clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

init: ## Create .env with generated secrets (never overwrites an existing file)
	@$(UV) python scripts/init_env.py

doctor: ## Check host prerequisites and probe hardware (CPU, RAM, GPU, VRAM)
	@$(UV) python scripts/probe_hardware.py

setup-models: ## Download pinned weights for PROFILE (asks you to accept licences)
	$(UV) python scripts/setup_models.py --profile $(PROFILE) $(if $(ACCEPT),--accept-licenses,)

verify-models: ## Verify downloaded weights against the registry and lock file
	$(UV) python scripts/setup_models.py --profile $(PROFILE) --verify-only

licenses: ## Compare registry licence fields with the upstream model cards
	$(UV) python scripts/verify_model_licenses.py

build: ## Build the application and model-server images for PROFILE
	$(DC) --profile models --profile web build

up-mock: ## Start infra + platform with in-process MOCK adapters (no weights needed)
	$(DC_MOCK) up -d --build --wait postgres redis nats api reasoning-agent event-worker

up: ## Start everything for PROFILE, including local model servers
	$(DC) --profile models up -d --build --wait

up-gpu: ## Start everything on an NVIDIA host (PROFILE=gpu-16g or gpu-24g)
	$(DC_GPU) --profile models up -d --build --wait

web-dev: ## Run the web app on the host with hot reload (after `make seed`)
	set -a; . ./.env; set +a; DUPLEX_API_URL=http://127.0.0.1:$${DUPLEX_API_PORT:-8080} pnpm --filter web dev

web: ## Start the web app container (after `make seed`)
	$(DC) --profile web up -d --build web

observability: ## Start Prometheus (9090), Grafana (3200) and an OpenTelemetry collector
	$(DC) --profile observability up -d prometheus grafana otel-collector

down: ## Stop the stack (keeps volumes)
	docker compose -f $(COMPOSE_DIR)/compose.yaml --env-file .env --profile models --profile web --profile observability down

logs: ## Tail platform logs
	$(DC) logs -f --tail=100 api reasoning-agent event-worker

ps: ## Show container status
	$(DC) --profile models --profile web ps

migrate: ## Apply database migrations
	$(DC) run --rm migrate

seed: ## Create the demo organisation, agent, tools and ingest the demo corpus
	$(DC) run --rm --no-deps -T reasoning-agent python scripts/seed_demo.py $(if $(ROTATE),--rotate-keys,) | $(UV) python scripts/apply_seed.py

test-unit: ## Unit tests on the host (no containers, mock adapters)
	$(UV) pytest tests/unit -q

test-integration: ## Integration tests against the running mock stack (make up-mock first)
	$(UV) pytest tests/integration tests/security -q -m integration

test: test-unit test-integration ## Unit + integration tests

e2e: ## End-to-end test with real local models (make up PROFILE=... first)
	$(UV) pytest tests/realtime -q -m realmodels -s

benchmark: ## Measure STT, TTS and LLM latency for the running profile
	$(DC) run --rm --no-deps reasoning-agent python scripts/benchmark_models.py

evaluate: ## Run the scripted evaluation scenarios against the running stack
	$(UV) python scripts/run_evaluation.py

load: ## Concurrent-session load test against the running stack (N=8 by default)
	$(UV) python tests/load/ws_load.py --sessions $(or $(N),8)

verify-egress: ## Verify that inference cannot leave the deployment
	$(UV) python scripts/verify_no_external_inference.py

openapi: ## Export the OpenAPI specification to docs/openapi.json
	$(UV) python scripts/export_openapi.py

schemas: ## Regenerate JSON Schema and TypeScript client types from the Python contracts
	$(UV) python scripts/export_schemas.py

lint: ## Ruff
	$(UV) ruff check packages services scripts tests

clean: ## Stop the stack and delete its volumes (database, bus state)
	docker compose -f $(COMPOSE_DIR)/compose.yaml --env-file .env --profile models --profile web --profile observability down -v
