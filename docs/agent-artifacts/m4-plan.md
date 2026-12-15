# M4 Implementation Plan — AWS Terraform, Helm on `k3s`, CI/CD & Cost-Controlled Runbook

> Archived approved Antigravity plan artifact (machine-local paths normalized to repository-relative paths).

## Goal Description

Milestone 4 delivers the **cloud-ready infrastructure, Kubernetes/Helm deployment packaging, CI/CD pipeline, and cost-controlled operational runbook** for FocusShield (`docs/SPEC.md` Sections 1, 2, 9 & `docs/adr/0001-aws-oss-stack-and-cost-model.md`).

Specifically, M4 accomplishes five things:
1. **Cloud-Parity Application Hardening**: Update `etl-worker` and `generator` `boto3` client setup so the exact same container images work with **LocalStack locally** (`AWS_ENDPOINT_URL` set) and **AWS IAM Instance Profile / IMDSv2 in `k3s`** (`AWS_ENDPOINT_URL=""`, no static keys). Bake Airflow DAGs into `services/airflow/Dockerfile` and add a lightweight `services/generator/Dockerfile` for in-cluster seeding.
2. **AWS `us-east-1` Terraform (`infra/terraform/`)**: Provision managed **S3** (7-day lifecycle expiry, `force_destroy = true`), **SQS + DLQ** (`60s` visibility timeout, `maxReceiveCount = 3`) with S3 `ObjectCreated` event notification, least-privilege **IAM** (EC2 instance profile with S3/SQS/SSM + optional GitHub OIDC deploy role), a single **EC2 Graviton (`t4g.large` default / `t4g.medium` option)** running `k3s` + `helm` with IMDSv2 hop limit `2`, and a **\$5/month AWS Budget** alert.
3. **Helm v3 Chart (`infra/helm/focus-shield/`)**: Package all 8 cloud workloads (**ClickHouse**, **PostgreSQL 16**, **Apache Airflow**, **ETL Worker**, **FastAPI**, **React Web UI**, **Prometheus**, **Grafana**) plus an optional one-shot **Generator Seed Job** and **Traefik Ingress**, keeping exact parity with local DDLs, alert rules, and the Grafana Ops dashboard.
4. **GitHub Actions CI/CD (`.github/workflows/ci.yml`)**: Automated lint/type-check/unit tests (Python + React), `terraform fmt/validate`, `helm lint/template` + schema validation, and multi-arch (`linux/amd64,linux/arm64`) Docker image builds pushed to `ghcr.io` on `main`.
5. **Cost-Controlled Runbook & Verification (`docs/RUNBOOK.md`, `Makefile`, `scripts/verify_m4_iac.sh`)**: Step-by-step `make aws-up` / `make aws-down` workflow documenting ~\$0.07/hr on-demand demo cost (`t4g.large`, ~\$0.14 per 2-hour demo) and \$0/mo when torn down.

```mermaid
flowchart TB
    subgraph GH["GitHub Actions (CI/CD)"]
        CI["Lint + Test + TF Validate + Helm Lint"] --> GHCR["GHCR Multi-Arch Images<br/>(linux/amd64, linux/arm64)"]
    end

    subgraph AWS["AWS us-east-1 (Provisioned by Terraform)"]
        S3["Managed S3 Bucket<br/>focus-shield-raw-logs-&lt;acct&gt;<br/>(7-day expiry)"]
        SQS["Managed SQS Queue<br/>focus-shield-ingest-queue<br/>(60s timeout)"]
        DLQ["Managed SQS DLQ<br/>focus-shield-ingest-dlq<br/>(maxReceiveCount=3)"]
        Budget["AWS Budget ($5/mo Alert)"]
        IAM["IAM Instance Profile<br/>(S3 + SQS + SSM)"]

        S3 -->|"ObjectCreated<br/>raw/*.jsonl.gz"| SQS
        SQS -.->|"After 3 failures"| DLQ

        subgraph EC2["Single EC2 Graviton (t4g.large default) — k3s + Helm"]
            Traefik["Traefik Ingress (:80)"]
            WebUI["web-ui"]
            API["api (:8000)"]
            ETL["etl-worker (:9101)"]
            Airflow["airflow (:8080)"]
            CH[("ClickHouse StatefulSet")]
            PG[("PostgreSQL 16 StatefulSet")]
            Prom["Prometheus (:9090)"]
            Graf["Grafana (:3000)"]

            Traefik --> WebUI
            Traefik --> API
            Traefik --> Graf
            WebUI --> API
            API --> PG
            API --> CH
            Airflow --> CH
            Airflow --> PG
            ETL --> CH
            Prom --> ETL
            Prom --> API
            Graf --> Prom
        end

        IAM -.->|"IMDSv2 (hop_limit=2)"| EC2
        ETL -->|"Poll & Delete"| SQS
        ETL -->|"GetObject"| S3
    end

    GHCR -.->|"Pull arm64 images"| EC2
```

---

## Key Decisions (Approved Before Execution)

1. **Local Validation Scope**: Stop at fully validated Terraform, Helm, Docker, and GitHub Actions CI artifacts locally (\$0 cloud spend until AWS account is ready).
2. **Default Graviton Instance Size (`t4g.large`)**: Measured live container RSS via `docker stats` (~3.40 GiB idle across Airflow + ClickHouse + Postgres + Grafana + Prometheus + API + ETL + Web UI + k3s, bursting to ~4.5 GiB during Airflow DAG runs). `t4g.large` (8 GiB RAM, ~\$0.067/hr = ~\$0.13 per 2-hour demo) eliminates OOM risk while keeping `t4g.medium` available as a single variable toggle.
3. **Globally Unique S3 Bucket Default**: `s3_bucket_name` defaults to `focus-shield-raw-logs-<aws_account_id>` to avoid global S3 bucket name collisions while allowing an explicit override.
4. **Keyless Access Everywhere**: EC2 IAM Instance Profile with IMDSv2 (`http_put_response_hop_limit = 2`) for pods, AWS SSM Session Manager for host shell access (no port 22 required), and optional GitHub Actions OIDC role.

---

## Proposed Changes

### 1. Cloud-Parity Hardening (`services/etl-worker`, `services/generator`, `services/airflow`)
- Normalize empty `AWS_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` strings to `None` and add `boto3_client_kwargs()` supporting both LocalStack and AWS IAM (IMDSv2) with unit tests.
- Bake `services/airflow/dags` into `services/airflow/Dockerfile`.
- Add `services/generator/Dockerfile` (`ENTRYPOINT ["focus-shield-generate"]`).

### 2. AWS `us-east-1` Terraform Infrastructure (`infra/terraform/`)
- `versions.tf`, `variables.tf`, `storage_events.tf`, `iam.tf`, `compute_k3s.tf`, `templates/k3s_userdata.sh.tftpl`, `budget.tf`, `outputs.tf`, `terraform.tfvars.example`.

### 3. Helm v3 Chart (`infra/helm/focus-shield/`)
- `Chart.yaml`, `values.yaml`, `values-aws-demo.yaml`, `files/focus-shield-ops.json`, `files/alert_rules.yml`.
- `templates/`: `_helpers.tpl`, `secrets.yaml`, `configmaps.yaml`, `clickhouse.yaml`, `postgres.yaml`, `etl-worker.yaml`, `airflow.yaml`, `api.yaml`, `web-ui.yaml`, `prometheus.yaml`, `grafana.yaml`, `ingress.yaml`, `generator-job.yaml`.

### 4. GitHub Actions CI/CD (`.github/workflows/ci.yml`)
- 5 jobs: `python-quality`, `web-ui-quality`, `terraform-validate`, `helm-validate` (`helm lint` + `helm template` + `kubeconform`), and `docker-build-publish` (multi-arch `linux/amd64,linux/arm64` to GHCR on `main`).

### 5. Runbook, Makefile & Verification Script
- `docs/RUNBOOK.md`, `Makefile` (`tf-*`, `aws-up`, `aws-down`, `helm-lint`, `verify-m4`), `scripts/verify_m4_iac.sh`.
