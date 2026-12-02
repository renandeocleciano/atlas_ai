# Atlas AI developer commands. Paid operations are separate, explicit targets.
SHELL := /bin/bash
UV := uv run

.PHONY: help setup up down migrate seed data api worker web dev test test-unit test-integration \
        test-e2e test-live lint typecheck format evaluate eval-rag eval-investigations \
        ft-dataset ft-baseline ft-train-local ft-eval-local eval-classifier-live \
        ft-submit-openai ft-submit-vertex ft-status evaluate-live-plan evaluate-live clean

help:  ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-22s %s\n", $$1, $$2}'

setup:  ## Install Python and web dependencies, create .env
	uv sync
	@test -f .env || cp .env.example .env
	cd apps/web && pnpm install

up:  ## Start PostgreSQL (pgvector)
	docker compose up -d db
	@until docker compose exec -T db pg_isready -U atlas -d atlas >/dev/null 2>&1; do sleep 1; done
	@echo "database ready on localhost:$${ATLAS_DB_PORT:-5442}"

down:  ## Stop containers (data volume is kept)
	docker compose down

migrate:  ## Apply database migrations and LangGraph checkpoint tables
	$(UV) atlas migrate

data:  ## Regenerate synthetic incident bundles (deterministic)
	$(UV) atlas generate-data

seed:  ## Load incidents, ingest documents, train the local TF-IDF baseline classifier
	$(UV) atlas seed
	$(UV) atlas ft-dataset
	$(UV) atlas ft-baseline

api:  ## Run the API on :8080
	$(UV) uvicorn atlas_api.main:app --host 127.0.0.1 --port 8080 --reload

worker:  ## Run an investigation worker
	$(UV) python -m investigation_worker

web:  ## Run the dashboard on :3000
	cd apps/web && pnpm dev

test: test-unit test-integration  ## Unit + integration tests (no paid calls)

test-unit:  ## Unit and contract tests (no database)
	$(UV) pytest tests/unit tests/contracts -q

test-integration:  ## Integration + e2e tests (needs `make up migrate`)
	$(UV) pytest tests/integration tests/end_to_end -q

test-live:  ## Live-provider tests. PAID. Requires keys.
	ATLAS_LIVE_TESTS=1 $(UV) pytest -m live -q

lint:  ## Ruff + import layering contracts (+ web lint)
	$(UV) ruff check packages apps/api workers tests
	$(UV) ruff format --check packages apps/api workers tests
	$(UV) lint-imports
	cd apps/web && pnpm lint

typecheck:  ## mypy (strict) + TypeScript
	$(UV) mypy
	cd apps/web && pnpm typecheck

format:
	$(UV) ruff format packages apps/api workers tests
	$(UV) ruff check --fix packages apps/api workers tests

evaluate: eval-rag eval-investigations  ## Deterministic evaluations (free, demo mode)
	$(UV) atlas eval-classifier --backends tfidf

eval-rag:
	$(UV) atlas eval-rag

eval-investigations:
	$(UV) atlas eval-investigations

# Evaluation-wide ceilings for the paid run; override on the command line, e.g. LIVE_MAX_COST=1.5.
LIVE_REPEATS ?= 3
LIVE_MAX_REQUESTS ?= 400
LIVE_MAX_TOKENS ?= 1500000
LIVE_MAX_COST ?= 3.00
LIVE_TIMEOUT_S ?= 300

evaluate-live-plan:  ## FREE: dry run of the live evaluation (expected calls, tokens, cost; no network)
	$(UV) atlas eval-investigations --dry-run --repeats $(LIVE_REPEATS)

evaluate-live:  ## PAID: all variants with live models, bounded by LIVE_MAX_* ceilings
	ATLAS_MODE=live $(UV) atlas eval-investigations --repeats $(LIVE_REPEATS) \
		--max-requests $(LIVE_MAX_REQUESTS) --max-tokens $(LIVE_MAX_TOKENS) \
		--max-cost $(LIVE_MAX_COST) --timeout-s $(LIVE_TIMEOUT_S) --confirm-cost

# ---------------------------------------------------------------- fine-tuning
ft-dataset:  ## Generate + validate the classifier dataset (deterministic)
	$(UV) atlas ft-dataset

ft-baseline:  ## Train the TF-IDF baseline classifier (seconds, local)
	$(UV) atlas ft-baseline

ft-train-local:  ## LoRA fine-tune a small open model locally with MLX (Apple Silicon, free, ~minutes)
	uv sync --extra finetune-local
	$(UV) atlas ft-train-local

ft-eval-local:  ## Evaluate base vs fine-tuned local model on the holdout set
	$(UV) atlas eval-classifier --backends tfidf,mlx-base-zero-shot,mlx-base-few-shot,mlx-lora

eval-classifier-live:  ## PAID: evaluate zero/few-shot (and fine-tuned, if registered) via API
	$(UV) atlas eval-classifier --backends llm-zero-shot,llm-few-shot,llm-finetuned --confirm-cost

ft-submit-openai:  ## PAID: submit an OpenAI fine-tuning job (requires eligible org)
	$(UV) atlas ft-submit --provider openai --confirm-cost

ft-submit-vertex:  ## PAID: submit a Vertex AI Gemini tuning job (requires GCP project)
	$(UV) atlas ft-submit --provider vertex --confirm-cost

ft-status:  ## Poll registered fine-tuning jobs and update the registry
	$(UV) atlas ft-status

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov
