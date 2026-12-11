SHELL := /bin/bash
COMPOSE := docker compose -f deploy/compose/docker-compose.yml --env-file .env

.PHONY: help run install up down logs dev-api dev-worker dev-web migrate seed lint typecheck test test-integration eval eval-answers build-images

help: ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

run: ## Start everything with one command (same as ./run.sh; pass ARGS="--live" etc.)
	./run.sh $(ARGS)

install: ## Install Python (uv) and JS (pnpm) dependencies
	uv sync --all-packages
	pnpm install

up: ## Start local infrastructure (postgres, qdrant, redis, azurite, keycloak, litellm, clamav, mailpit)
	$(COMPOSE) up -d

down: ## Stop local infrastructure
	$(COMPOSE) down

logs: ## Tail local infrastructure logs
	$(COMPOSE) logs -f --tail=100

migrate: ## Apply database migrations (as raas_migrator)
	uv run --package raas-api alembic -c apps/api/alembic.ini upgrade heads

seed: ## Seed the "Acme Cloud" demo tenant
	uv run --package raas-api python -m raas_api.seed

dev-api: ## Run the FastAPI service with reload
	uv run --package raas-api uvicorn raas_api.main:app --reload --port 8000

dev-worker: ## Run the Procrastinate worker (all queues)
	uv run --package raas-worker procrastinate --app=raas_worker.app.app worker

dev-web: ## Run the Next.js web app (mock API mode by default)
	pnpm --filter @raas/web dev

lint: ## Lint Python and JS
	uv run ruff check .
	uv run ruff format --check .
	uv run lint-imports
	pnpm -r --if-present lint

typecheck: ## Type-check Python and TS
	uv run mypy packages/core/src apps/api/src apps/worker/src apps/mcp/src evals/src scripts/run.py
	pnpm -r --if-present typecheck

test: ## Unit tests (Python + JS)
	uv run pytest -m "not integration"
	pnpm -r --if-present test

test-integration: ## Integration tests (requires RAAS_TEST_DATABASE_URL)
	uv run pytest -m integration

eval: ## Retrieval eval (needs a migrated Postgres + Qdrant; ARGS="--embedder litellm --reranker tei")
	uv run python -m raas_evals lint
	uv run python -m raas_evals retrieval --check $(ARGS)

eval-answers: ## Answer-quality eval (offline models by default; ARGS="--llm litellm --embedder litellm")
	uv run python -m raas_evals answers --check $(ARGS)

build-images: ## Build all Docker images locally
	docker build -f deploy/docker/backend.Dockerfile -t raas-backend:local .
	docker build -f deploy/docker/web.Dockerfile -t raas-web:local .
