# M4 Walkthrough — AWS Terraform (`us-east-1`), Helm on `k3s`, CI/CD & Cost-Controlled Runbook

> Archived verified Antigravity walkthrough artifact (machine-local paths normalized to repository-relative paths).

## What Was Built

Milestone 4 delivers complete cloud infrastructure-as-code, Kubernetes/Helm packaging, CI/CD automation, and an operational cost-control runbook so FocusShield can be provisioned on AWS on demand and torn down to **\$0/month**:

1. **AWS Cloud-Parity Application Hardening (`services/etl-worker`, `services/generator`, `services/airflow`)**
   - `services/etl-worker/src/focus_shield_etl/{config,worker}.py` & `services/generator/src/focus_shield_generator/{config,uploader}.py`: Added `boto3_client_kwargs()` and empty-string normalization so setting `AWS_ENDPOINT_URL=""` omits static keys and lets `boto3` authenticate automatically via **EC2 IAM Instance Profile (IMDSv2)** in `k3s`, while preserving zero-config LocalStack defaults locally.
   - `services/airflow/Dockerfile`: Baked `services/airflow/dags` into `/opt/airflow/dags` for Kubernetes pods without host bind-mounts.
   - `services/generator/Dockerfile`: Added minimal CLI container (`ENTRYPOINT ["focus-shield-generate"]`) for in-cluster seeding against real AWS S3.

2. **AWS `us-east-1` Terraform Infrastructure (`infra/terraform/`)**
   - `versions.tf` & `.terraform.lock.hcl`: Terraform `>= 1.6.0` with pinned `hashicorp/aws v5.100.0` (multi-platform checksums for macOS ARM64 + Linux CI).
   - `storage_events.tf`: Managed S3 bucket (`focus-shield-raw-logs-<account_id>` default for global uniqueness, `force_destroy = true`, AES256, public-access block, 7-day lifecycle expiry on `raw/`), SQS main queue (`focus-shield-ingest-queue`, `60s` visibility timeout, `maxReceiveCount = 3`) + DLQ (`focus-shield-ingest-dlq`), scoped SQS queue policy, and S3 `ObjectCreated` notification filtering `raw/*.jsonl.gz`.
   - `iam.tf`: Least-privilege EC2 IAM Role & Instance Profile (S3 bucket read/write/list + SQS consume/delete/metrics + `AmazonSSMManagedInstanceCore` for keyless SSM access) plus optional keyless GitHub Actions OIDC role.
   - `compute_k3s.tf` & `templates/k3s_userdata.sh.tftpl`: Single EC2 Graviton node (`t4g.large` default — sized from real `docker stats` RSS of ~3.4 GiB idle / ~4.5 GiB under Airflow DAG load; `t4g.medium` supported via variable), encrypted 30 GiB `gp3` volume, **IMDSv2 `http_put_response_hop_limit = 2`** for pod access, and cloud-init installing `k3s` + `helm`.
   - `budget.tf`: Monthly **\$5 AWS Budget** (`focus-shield-monthly-budget`) with 80% actual / 100% forecasted email alerts.
   - `variables.tf`, `outputs.tf`, `terraform.tfvars.example`: Ready-to-copy config and direct `ssm_connect_command` / `helm_install_command` outputs.

3. **Self-Contained Helm v3 Chart (`infra/helm/focus-shield/`)**
   - `Chart.yaml`, `values.yaml`, `values-aws-demo.yaml`, `templates/_helpers.tpl`, `templates/secrets.yaml`, `templates/configmaps.yaml`: Full config/DDL/alert/dashboard parity with local Docker Compose.
   - Workload templates (`clickhouse.yaml`, `postgres.yaml`, `etl-worker.yaml`, `airflow.yaml`, `api.yaml`, `web-ui.yaml`, `prometheus.yaml`, `grafana.yaml`, `ingress.yaml`, `generator-job.yaml`): Deploys StatefulSets with `local-path` PVCs, init-container startup ordering for Airflow, Traefik Ingress (`/` for Web UI + API/Swagger, `/grafana` for Ops dashboard), and an optional one-shot 5-source generator `Job`.

4. **GitHub Actions CI/CD (`.github/workflows/ci.yml`)**
   - 5 jobs: `python-quality`, `web-ui-quality`, `terraform-validate`, `helm-validate` (including `kubeconform` K8s schema check and asset parity diff), and `docker-build-publish` (PR build check + multi-arch `linux/amd64,linux/arm64` GHCR push on `main` for Graviton compatibility).

5. **Runbook, Makefile & Automated Verification (`docs/RUNBOOK.md`, `Makefile`, `scripts/verify_m4_iac.sh`)**
   - `docs/RUNBOOK.md`: Cost table (\$0 local, ~\$0.14 per 2-hour `t4g.large` demo, \$0 post-teardown), step-by-step `make aws-up` → SSM → Helm deploy → seed → `make aws-down` guide, and troubleshooting table.
   - `Makefile`: Added `tf-init`, `tf-validate`, `tf-plan`, `aws-up`, `aws-down`, `helm-lint`, `verify-m4`.
   - `scripts/verify_m4_iac.sh`: Validates Terraform formatting/config, Grafana & Prometheus chart asset parity, `helm lint` + `helm template` (with automatic `alpine/helm:3.16.4` Docker fallback), all 25 rendered Kubernetes manifests, and `.github/workflows/ci.yml`.

---

## Validation Results

| Verification Gate | Command | Result |
| :--- | :--- | :--- |
| Python Lint | `.venv/bin/ruff check .` | **PASS** (`All checks passed!`) |
| Python Strict Types | `.venv/bin/mypy libs services` | **PASS** (`Success: no issues found in 40 source files`) |
| Python Unit Tests | `.venv/bin/pytest` | **PASS** (`42 passed in 0.63s`, including LocalStack vs. AWS IAM `boto3` tests) |
| React Web UI Lint & Build | `npm --prefix services/web-ui run lint && build` | **PASS** (0 ESLint errors; `tsc -b && vite build` in `1.66s`) |
| Terraform + Helm + CI Verification | `scripts/verify_m4_iac.sh` | **PASS** (`terraform fmt`/`validate` OK; `helm lint` 0 failed; 25 K8s manifests & 5 CI jobs validated; dashboard/alert parity 0 diff) |
| Docker Image Builds & Smoke Test | `docker build` (`generator`, `airflow`, `etl-worker`) + `--dry-run` | **PASS** (all 3 images built; `generator` emitted structured JSON across all 5 sources; `daily_screentime_rollup.py` baked into Airflow image) |
