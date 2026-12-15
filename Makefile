.PHONY: help sync lint format test ui-install ui-lint ui-build ui-dev up down logs verify-m1 verify-m2 verify-m3

COMPOSE_FILE := infra/local/docker-compose.yml

help: ## Show available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

sync: ## Sync Python dependencies via uv
	uv sync

lint: ## Run ruff linter and mypy type-checker
	uv run ruff check .
	uv run mypy libs services

format: ## Format Python code with ruff
	uv run ruff format .

test: ## Run pytest across libs and services
	uv run pytest

ui-install: ## Install React Web UI dependencies
	npm --prefix services/web-ui install

ui-lint: ## Lint React Web UI
	npm --prefix services/web-ui run lint

ui-build: ## Build React Web UI production bundle
	npm --prefix services/web-ui run build

ui-dev: ## Start React Web UI dev server (http://localhost:5173)
	npm --prefix services/web-ui run dev

up: ## Start local Docker Compose stack (M1+)
	docker compose -f $(COMPOSE_FILE) up -d --build

down: ## Stop local Docker Compose stack and remove volumes
	docker compose -f $(COMPOSE_FILE) down -v

logs: ## Tail local Docker Compose logs
	docker compose -f $(COMPOSE_FILE) logs -f

verify-m1: ## Run M1 end-to-end POC smoke test
	scripts/verify_m1_poc.sh

verify-m2: ## Run M2 OLAP + FastAPI + React E2E verification
	scripts/verify_m2_olap_api.sh

verify-m3: ## Run M3 5-source, DLQ chaos, and Prometheus/Grafana verification
	scripts/verify_m3_resilience.sh
