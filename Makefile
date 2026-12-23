.PHONY: help sync lint format test ui-install ui-lint ui-build ui-dev ext-install ext-lint ext-test ext-build collector-init collector-run collector-status ios-check ios-sync up stop start down logs seed-backfill stream-demo verify-m1 verify-m2 verify-m3 tf-init tf-validate tf-plan aws-up aws-down aws-tunnel aws-tunnel-ops aws-tunnel-airflow aws-tunnel-grafana aws-tunnel-api helm-lint verify-m4 verify-m6 verify-m7 verify-m8 verify-m9

DOCKER       ?= $(shell command -v docker 2>/dev/null || echo /Applications/Docker.app/Contents/Resources/bin/docker)
COMPOSE_FILE := infra/local/docker-compose.yml
TF_DIR       := infra/terraform
HELM_CHART   := infra/helm/focus-shield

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

ext-install: ## Install Chrome MV3 extension dependencies
	npm --prefix services/browser-ext install

ext-lint: ## Lint Chrome MV3 extension
	npm --prefix services/browser-ext run lint

ext-test: ## Run Chrome MV3 extension unit tests
	npm --prefix services/browser-ext run test

ext-build: ## Build Chrome MV3 extension into services/browser-ext/dist/
	npm --prefix services/browser-ext run build

collector-init: ## Initialize ~/.focus-shield/config.toml (mode 0600) with local loopback token
	uv run focus-shield-collector init

collector-run: ## Run foreground macOS edge collector + Chrome loopback hub (127.0.0.1:47123)
	uv run focus-shield-collector run

collector-status: ## Show macOS edge collector config and SQLite WAL spool queue status
	uv run focus-shield-collector status

ios-check: ## Inspect macOS knowledgeC.db for Full Disk Access and synced iPhone Screen Time
	uv run focus-shield-collector ios-check

ios-sync: ## Sync iPhone Screen Time from macOS knowledgeC.db (optional DAYS=7) and flush upstream
	@if [ -n "$$DAYS" ]; then \
	  uv run focus-shield-collector ios-sync --days "$$DAYS" --flush; \
	else \
	  uv run focus-shield-collector ios-sync --flush; \
	fi

up: ## Start local Docker Compose stack (M1+)
	$(DOCKER) compose -f $(COMPOSE_FILE) up -d --build

stop: ## Pause local Docker Compose stack while preserving personal database volumes
	$(DOCKER) compose -f $(COMPOSE_FILE) stop

start: ## Resume paused local Docker Compose stack without wiping volumes
	$(DOCKER) compose -f $(COMPOSE_FILE) start

down: ## Stop local Docker Compose stack and DELETE all local volumes
	$(DOCKER) compose -f $(COMPOSE_FILE) down -v

logs: ## Tail local Docker Compose logs
	$(DOCKER) compose -f $(COMPOSE_FILE) logs -f

seed-backfill: ## Backfill N days (default SEED_DAYS=30) into local stack and trigger Airflow auto_discover rollup
	@DAYS="$${SEED_DAYS:-30}"; \
	echo "Seeding $$DAYS days of realistic 5-source Screen Time data into LocalStack S3..."; \
	AWS_ENDPOINT_URL=http://localhost:4566 AWS_REGION=us-east-1 AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test \
	  uv run focus-shield-generate --source all --days "$$DAYS" --count 25 --profile realistic; \
	echo "Waiting for local ETL worker to drain SQS queue..."; \
	$(DOCKER) compose -f $(COMPOSE_FILE) exec -T etl-worker python -c 'import os, time, boto3; kw = {"region_name": os.environ["AWS_REGION"]}; kw.update({"endpoint_url": os.environ["AWS_ENDPOINT_URL"], "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"], "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"]} if os.environ.get("AWS_ENDPOINT_URL") else {}); sqs = boto3.client("sqs", **kw); q = sqs.get_queue_url(QueueName=os.environ["SQS_QUEUE_NAME"])["QueueUrl"]; streak = 0; [((streak := streak + 1) if (int(a["ApproximateNumberOfMessages"]) == 0 and int(a["ApproximateNumberOfMessagesNotVisible"]) == 0) else (streak := 0), time.sleep(2) if streak < 2 else None) for _ in range(60) if streak < 2 for a in [sqs.get_queue_attributes(QueueUrl=q, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]]]'; \
	echo "Triggering Airflow daily_screentime_rollup with auto_discover=true..."; \
	$(DOCKER) compose -f $(COMPOSE_FILE) exec -T airflow \
	  airflow dags trigger daily_screentime_rollup --conf '{"auto_discover": true, "lookback_hours": 24}'

stream-demo: ## Trigger live Hot Path alert bursts via private API (http://localhost:8000, works locally or over aws-tunnel-ops)
	uv run focus-shield-stream-sim --scenario "$${SCENARIO:-all}" --target api --api-url "$${FOCUS_SHIELD_API_URL:-http://localhost:8000}"

verify-m1: ## Run M1 end-to-end POC smoke test
	scripts/verify_m1_poc.sh

verify-m2: ## Run M2 OLAP + FastAPI + React E2E verification
	scripts/verify_m2_olap_api.sh

verify-m3: ## Run M3 5-source, DLQ chaos, and Prometheus/Grafana verification
	scripts/verify_m3_resilience.sh

tf-init: ## Initialize Terraform providers (local backend)
	terraform -chdir=$(TF_DIR) init

tf-validate: ## Format-check and validate Terraform IaC
	terraform -chdir=$(TF_DIR) fmt -check -recursive
	terraform -chdir=$(TF_DIR) validate

tf-plan: ## Preview AWS Terraform changes
	terraform -chdir=$(TF_DIR) plan

aws-up: ## Provision AWS us-east-1 demo stack (S3, SQS/DLQ, IAM, EC2 k3s, $5 budget)
	terraform -chdir=$(TF_DIR) init
	terraform -chdir=$(TF_DIR) apply

aws-down: ## Destroy all AWS demo resources (returns spend to $0/mo)
	terraform -chdir=$(TF_DIR) destroy

aws-tunnel: ## Open App Plane SSM tunnel (http://localhost:8080 -> EC2:80, React UI + /v1/* only)
	@REGION="$${AWS_REGION:-ap-southeast-2}"; \
	LOCAL_PORT="$${LOCAL_PORT:-8080}"; \
	INSTANCE_ID=$$(aws ec2 describe-instances --region "$$REGION" \
	  --filters "Name=tag:Name,Values=focus-shield-k3s-node" "Name=instance-state-name,Values=running" \
	  --query "Reservations[0].Instances[0].InstanceId" --output text); \
	if [ -z "$$INSTANCE_ID" ] || [ "$$INSTANCE_ID" = "None" ]; then \
	  echo "No running focus-shield-k3s-node found in $$REGION." >&2; exit 1; \
	fi; \
	echo "Opening App Plane SSM tunnel: http://localhost:$$LOCAL_PORT/ -> $$INSTANCE_ID:80 ($$REGION)"; \
	echo "  React Web UI:  http://localhost:$$LOCAL_PORT/"; \
	echo "  (For Airflow, Grafana, and Swagger UI, run: make aws-tunnel-ops)"; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters "{\"portNumber\":[\"80\"],\"localPortNumber\":[\"$$LOCAL_PORT\"]}"

aws-tunnel-ops: ## Open all Ops/Dev Plane SSM tunnels (Airflow :8081, Grafana :3001, API Swagger :8000)
	@REGION="$${AWS_REGION:-ap-southeast-2}"; \
	INSTANCE_ID=$$(aws ec2 describe-instances --region "$$REGION" \
	  --filters "Name=tag:Name,Values=focus-shield-k3s-node" "Name=instance-state-name,Values=running" \
	  --query "Reservations[0].Instances[0].InstanceId" --output text); \
	if [ -z "$$INSTANCE_ID" ] || [ "$$INSTANCE_ID" = "None" ]; then \
	  echo "No running focus-shield-k3s-node found in $$REGION." >&2; exit 1; \
	fi; \
	echo "Opening Ops & Dev Plane SSM tunnels to $$INSTANCE_ID ($$REGION) — press Ctrl+C to close all:"; \
	echo "  Airflow:  http://localhost:8081/      (NodePort 30080)"; \
	echo "  Grafana:  http://localhost:3001/      (NodePort 30030)"; \
	echo "  Swagger:  http://localhost:8000/docs  (NodePort 30088)"; \
	trap 'kill 0' INT TERM EXIT; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters '{"portNumber":["30080"],"localPortNumber":["8081"]}' </dev/null & \
	sleep 1; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters '{"portNumber":["30030"],"localPortNumber":["3001"]}' </dev/null & \
	sleep 1; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters '{"portNumber":["30088"],"localPortNumber":["8000"]}' </dev/null & \
	wait

aws-tunnel-airflow: ## Open Ops Plane SSM tunnel for Airflow UI only (http://localhost:8081 -> EC2:30080)
	@REGION="$${AWS_REGION:-ap-southeast-2}"; \
	LOCAL_PORT="$${AIRFLOW_LOCAL_PORT:-8081}"; \
	INSTANCE_ID=$$(aws ec2 describe-instances --region "$$REGION" \
	  --filters "Name=tag:Name,Values=focus-shield-k3s-node" "Name=instance-state-name,Values=running" \
	  --query "Reservations[0].Instances[0].InstanceId" --output text); \
	if [ -z "$$INSTANCE_ID" ] || [ "$$INSTANCE_ID" = "None" ]; then \
	  echo "No running focus-shield-k3s-node found in $$REGION." >&2; exit 1; \
	fi; \
	echo "Opening Airflow Ops SSM tunnel: http://localhost:$$LOCAL_PORT/ -> $$INSTANCE_ID:30080 ($$REGION)"; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters "{\"portNumber\":[\"30080\"],\"localPortNumber\":[\"$$LOCAL_PORT\"]}"

aws-tunnel-grafana: ## Open Ops Plane SSM tunnel for Grafana only (http://localhost:3001 -> EC2:30030)
	@REGION="$${AWS_REGION:-ap-southeast-2}"; \
	LOCAL_PORT="$${GRAFANA_LOCAL_PORT:-3001}"; \
	INSTANCE_ID=$$(aws ec2 describe-instances --region "$$REGION" \
	  --filters "Name=tag:Name,Values=focus-shield-k3s-node" "Name=instance-state-name,Values=running" \
	  --query "Reservations[0].Instances[0].InstanceId" --output text); \
	if [ -z "$$INSTANCE_ID" ] || [ "$$INSTANCE_ID" = "None" ]; then \
	  echo "No running focus-shield-k3s-node found in $$REGION." >&2; exit 1; \
	fi; \
	echo "Opening Grafana Ops SSM tunnel: http://localhost:$$LOCAL_PORT/ -> $$INSTANCE_ID:30030 ($$REGION)"; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters "{\"portNumber\":[\"30030\"],\"localPortNumber\":[\"$$LOCAL_PORT\"]}"

aws-tunnel-api: ## Open Dev/Ops Plane SSM tunnel for FastAPI Swagger/OpenAPI (http://localhost:8000/docs -> EC2:30088)
	@REGION="$${AWS_REGION:-ap-southeast-2}"; \
	LOCAL_PORT="$${API_LOCAL_PORT:-8000}"; \
	INSTANCE_ID=$$(aws ec2 describe-instances --region "$$REGION" \
	  --filters "Name=tag:Name,Values=focus-shield-k3s-node" "Name=instance-state-name,Values=running" \
	  --query "Reservations[0].Instances[0].InstanceId" --output text); \
	if [ -z "$$INSTANCE_ID" ] || [ "$$INSTANCE_ID" = "None" ]; then \
	  echo "No running focus-shield-k3s-node found in $$REGION." >&2; exit 1; \
	fi; \
	echo "Opening FastAPI Dev/Ops SSM tunnel: http://localhost:$$LOCAL_PORT/docs -> $$INSTANCE_ID:30088 ($$REGION)"; \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters "{\"portNumber\":[\"30088\"],\"localPortNumber\":[\"$$LOCAL_PORT\"]}"

helm-lint: ## Lint and template-check the FocusShield Helm chart
	helm lint $(HELM_CHART)
	helm lint $(HELM_CHART) -f $(HELM_CHART)/values-aws-demo.yaml --set generatorJob.enabled=true

verify-m4: ## Validate Terraform, Helm chart, CI workflow, and chart asset parity
	scripts/verify_m4_iac.sh

verify-m6: ## Run M6 30-day realistic backfill & Airflow auto_discover E2E verification
	scripts/verify_m6_backfill.sh

verify-m7: ## Run M7 Redpanda streaming, SSE, read-only App Plane, DLQ & S3 bridge E2E verification
	scripts/verify_m7_streaming.sh

verify-m8: ## Run M8 macOS + Chrome collector loopback, privacy, Hot Path alerts & S3 fallback E2E verification
	scripts/verify_m8_collectors.sh

verify-m9: ## Run M9 iOS knowledgeC.db sync, Mac exclusion, live alert & ClickHouse E2E verification
	scripts/verify_m9_ios.sh
