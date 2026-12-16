.PHONY: help sync lint format test ui-install ui-lint ui-build ui-dev up down logs verify-m1 verify-m2 verify-m3 tf-init tf-validate tf-plan aws-up aws-down aws-tunnel aws-tunnel-ops aws-tunnel-airflow aws-tunnel-grafana aws-tunnel-api helm-lint verify-m4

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
	  --parameters '{"portNumber":["30080"],"localPortNumber":["8081"]}' & \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters '{"portNumber":["30030"],"localPortNumber":["3001"]}' & \
	aws ssm start-session --region "$$REGION" --target "$$INSTANCE_ID" \
	  --document-name AWS-StartPortForwardingSession \
	  --parameters '{"portNumber":["30088"],"localPortNumber":["8000"]}' & \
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
