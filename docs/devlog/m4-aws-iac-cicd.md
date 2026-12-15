# M4 — AWS Terraform (`us-east-1`), Helm on `k3s`, CI/CD & Cost-Controlled Runbook

- **Date**: 2026-12-15
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m4-plan.md`, `docs/agent-artifacts/m4-walkthrough.md`

## Goal
Deliver cloud-ready AWS `us-east-1` Terraform IaC, a self-contained Helm v3 chart deploying all 8 FocusShield workloads onto single-node Graviton `k3s`, GitHub Actions CI/CD with multi-arch GHCR builds, and a cost-controlled operational runbook (`make aws-up` / `make aws-down`).

## What Was Built
- **AWS Cloud-Parity Hardening (`services/etl-worker/`, `services/generator/`, `services/airflow/`)**:
  - Normalized empty `AWS_ENDPOINT_URL` / static credential strings to `None` and added `boto3_client_kwargs()` in `EtlWorkerSettings` and `GeneratorSettings` so pods authenticate via EC2 IAM Instance Profile (IMDSv2) on AWS while retaining zero-config LocalStack defaults locally, backed by unit tests.
  - Baked `services/airflow/dags` into `services/airflow/Dockerfile` for Kubernetes pods without host bind-mounts, and created `services/generator/Dockerfile` for in-cluster S3 seeding.
- **AWS `us-east-1` Terraform (`infra/terraform/`)**:
  - `versions.tf` & `.terraform.lock.hcl` (pinned `hashicorp/aws v5.100.0`, default project tags), `variables.tf`, `terraform.tfvars.example`, `outputs.tf`.
  - `storage_events.tf`: Private AES256 S3 bucket (`focus-shield-raw-logs-<account_id>` default, `force_destroy = true`, 7-day lifecycle expiry on `raw/`), SQS main queue (`focus-shield-ingest-queue`, `60s` visibility timeout, `maxReceiveCount = 3`) + DLQ (`focus-shield-ingest-dlq`), scoped queue policy, and S3 `ObjectCreated` notification for `raw/*.jsonl.gz`.
  - `iam.tf`: Least-privilege EC2 IAM role/instance profile (S3 bucket read/write/list, SQS consume/delete/metrics, `AmazonSSMManagedInstanceCore`) plus optional keyless GitHub Actions OIDC provider & deploy role.
  - `compute_k3s.tf` & `templates/k3s_userdata.sh.tftpl`: Single EC2 Graviton node (`t4g.large` default), default VPC (zero NAT Gateway cost), encrypted 30 GiB `gp3` volume, IMDSv2 `http_put_response_hop_limit = 2`, and cloud-init installing `k3s` + `helm`.
  - `budget.tf`: Monthly \$5 AWS Budget (`focus-shield-monthly-budget`) with 80% actual / 100% forecasted email alerts.
- **Helm v3 Chart (`infra/helm/focus-shield/`)**:
  - Self-contained chart (`Chart.yaml`, `values.yaml`, `values-aws-demo.yaml`, `files/focus-shield-ops.json`, `files/alert_rules.yml`, and 12 Kubernetes templates) deploying ClickHouse & PostgreSQL 16 StatefulSets (`local-path` PVCs), Airflow (`LocalExecutor` with datastore wait init-container), ETL Worker, FastAPI, React Web UI (`nginx` ConfigMap), Prometheus, Grafana (`/grafana` subpath), Traefik Ingress, and optional one-shot generator `Job`.
- **GitHub Actions CI/CD (`.github/workflows/ci.yml`)**:
  - 5 jobs: `python-quality`, `web-ui-quality`, `terraform-validate`, `helm-validate` (`helm lint`, `helm template`, `kubeconform -strict`, and local-vs-chart asset parity diff), and `docker-build-publish` (PR validation + multi-arch `linux/amd64,linux/arm64` GHCR publishing on `main`).
- **Runbook, Makefile & Verification (`docs/RUNBOOK.md`, `Makefile`, `scripts/verify_m4_iac.sh`)**:
  - Added `docs/RUNBOOK.md` covering cost breakdown, bring-up, teardown, and troubleshooting; added `tf-*`, `aws-up`, `aws-down`, `helm-lint`, and `verify-m4` targets to `Makefile`; created `scripts/verify_m4_iac.sh`.

## Key Decisions & Trade-offs
- **Empirical EC2 Graviton Sizing (`t4g.large` default vs. `t4g.medium`)**: Live `docker stats` profiling showed the 8 non-LocalStack containers plus OS/`k3s` idle at ~3.40 GiB RSS and burst to ~4.5 GiB during Airflow DAG runs. Defaulting to `t4g.large` (8 GiB, ~\$0.07/hr = ~\$0.14 per 2-hour demo) eliminates OOM risk for ~6¢ extra per demo while keeping `t4g.medium` selectable via `terraform.tfvars`.
- **Keyless AWS Auth Everywhere**: EC2 IAM Instance Profile + IMDSv2 (`hop_limit = 2`) for pods, SSM Session Manager instead of open port 22 / `.pem` keys, and optional GitHub OIDC role instead of static AWS keys.
- **Local Verification Boundary**: Verified Terraform, Helm, Kubernetes manifests, CI YAML, and Docker builds locally (\$0 cloud spend) so the user can create their AWS account and run `make aws-up` / `make aws-down` whenever ready.

## Verification Evidence
- `.venv/bin/ruff check .` → `All checks passed!`
- `.venv/bin/mypy libs services` → `Success: no issues found in 40 source files`
- `.venv/bin/pytest` → `42 passed in 0.63s` (including LocalStack vs. AWS IAM `boto3` client tests)
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → ESLint 0 errors; Vite production build succeeded (`1.66s`)
- `scripts/verify_m4_iac.sh` → `PASS`:
  - `terraform fmt -check -recursive` + `terraform init -backend=false` (`hashicorp/aws v5.100.0`) + `terraform validate` → `Success! The configuration is valid.`
  - `diff -u` parity check between local and Helm chart for `focus-shield-ops.json` and `alert_rules.yml` → 0 diffs.
  - `helm lint` (default & `values-aws-demo.yaml` + `generatorJob.enabled=true`) via `alpine/helm:3.16.4` → 0 failed; `helm template` rendered and validated 25 Kubernetes manifests.
  - `.github/workflows/ci.yml` YAML parsed and validated all 5 CI jobs.
- `docker build` (`generator`, `airflow`, `etl-worker`) + container smoke tests → all 3 images built cleanly; `focus-shield-generator` emitted structured JSON across all 5 sources; `daily_screentime_rollup.py` verified inside Airflow image.

## Lessons Learned / Next Slice
- **IMDSv2 Hop Limit for Kubernetes Pods on EC2**: Default EC2 IMDSv2 `http_put_response_hop_limit` is `1`, which blocks containerized pods inside `k3s` (an extra network hop away) from fetching IAM instance credentials. Setting `http_put_response_hop_limit = 2` in Terraform avoids `NoCredentialsError` at deploy time.
- **Helm Chart Asset Templating**: Files containing `{{ ... }}` syntax (Prometheus alert annotations like `{{ $value }}` and Grafana legend templates like `{{source}}`) should live under `files/` and be loaded via `.Files.Get` rather than inline Go template strings, eliminating escaping errors and enabling direct `diff` parity checks against `infra/local/`.
- **Next Slice (M5)**: Portfolio polish — comprehensive interview-ready root `README.md`, architecture visuals, and curated walkthrough links across `docs/SPEC.md`, `docs/adr/`, `docs/RUNBOOK.md`, `docs/devlog/`, and `docs/agent-artifacts/`.
