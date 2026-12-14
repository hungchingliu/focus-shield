.PHONY: help sync lint format test up down logs verify-m1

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

up: ## Start local Docker Compose stack (M1+)
	docker compose -f $(COMPOSE_FILE) up -d --build

down: ## Stop local Docker Compose stack and remove volumes
	docker compose -f $(COMPOSE_FILE) down -v

logs: ## Tail local Docker Compose logs
	docker compose -f $(COMPOSE_FILE) logs -f

verify-m1: ## Run M1 end-to-end POC smoke test
	scripts/verify_m1_poc.sh
