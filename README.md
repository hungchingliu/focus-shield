# FocusShield — Event-Driven Screen Time DataHub

[![CI/CD](https://github.com/hungchingliu/focus-shield/actions/workflows/ci.yml/badge.svg)](https://github.com/hungchingliu/focus-shield/actions/workflows/ci.yml)

**FocusShield** is an end-to-end, event-driven Screen Time analytics DataHub built to mirror a production multi-source telemetry & threat-data hub architecture — **raw object landing → event notification → ETL worker → columnar OLAP store → scheduled Airflow daily rollups → relational serving store → hybrid REST API + React UI + Prometheus/Grafana observability + Terraform/Helm/CI/CD** — re-architected onto **AWS (`us-east-1`)** and **open-source data engines** at minimal cost (`$0/mo` locally, `~$0.14` per 2-hour live AWS demo, `$0/mo` after `make aws-down`).

Every milestone (`M0`–`M5`) was co-developed with **Antigravity** using spec-first design, ADRs, Planning gates, automated verification scripts, and archived engineering artifacts in [`docs/devlog/`](docs/devlog/) and [`docs/agent-artifacts/`](docs/agent-artifacts/).

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Producers["5 Heterogeneous Sources (OCSF-Style Envelope)"]
        S1["ios-screentime-mock"]
        S2["macos-window-mock"]
        S3["browser-ext-mock"]
        S4["chat-ping-mock (Raw Pings)"]
        S5["calendar-mock"]
    end

    subgraph Ingestion["Event-Driven Ingestion (LocalStack / AWS)"]
        S3B["S3: focus-shield-raw-logs (.jsonl.gz)"]
        SQS["SQS: focus-shield-ingest-queue"]
        DLQ["SQS DLQ: focus-shield-ingest-dlq"]
        ETL["ETL Worker (Ping Adapter, Validate, Midnight Split)"]

        S3B -->|"ObjectCreated"| SQS
        SQS -.->|"After 3 retries"| DLQ
        SQS -->|"Poll & Delete"| ETL
        ETL -->|"GetObject"| S3B
    end

    subgraph Analytics["OLAP Rollup & Hybrid Serving"]
        CH[("ClickHouse: raw_activity_events (ReplacingMergeTree)")]
        AF["Airflow DAG: daily_screentime_rollup"]
        PG[("PostgreSQL 16: daily_*_summary")]
        API["FastAPI + OpenAPI/Swagger (/v1/*)"]
        UI["React Web UI (:3000)"]

        ETL -->|"Batch Insert"| CH
        AF -->|"1. Deduplicated FINAL Rollup"| CH
        AF -->|"2. Idempotent Upsert"| PG
        API -->|"Trends & Breakdowns"| PG
        API -->|"Raw Session Drill-Down"| CH
        UI -->|"REST JSON"| API
    end

    subgraph Ops["Engineering Observability"]
        Prom["Prometheus (:9090 + Alert Rules)"]
        Graf["Grafana Ops Dashboard (:3001)"]

        ETL -.->|"/metrics :9101"| Prom
        API -.->|"/metrics :8000"| Prom
        Prom --> Graf
    end

    S1 --> S3B
    S2 --> S3B
    S3 --> S3B
    S4 --> S3B
    S5 --> S3B
```

---

## Live Previews (Product UI vs. Engineering Ops)

FocusShield enforces a clean separation of concerns between **end-user product analytics** (`services/web-ui`) and **engineering pipeline observability** (`Prometheus` + `Grafana`).

### 1. Screen Time Analytics Web UI (`http://localhost:3000`)
*Interactive KPI cards, clickable daily trend line chart, clickable category bar chart, daily app table (sourced from PostgreSQL), raw interval session drill-down drawer (sourced from ClickHouse), and one-click Swagger UI link.*

![FocusShield React Screen Time Dashboard](docs/agent-artifacts/m2-dashboard.png)

### 2. DataHub Operations Dashboard (`http://localhost:3001`)
*Auto-provisioned Grafana Ops dashboard powered by Prometheus: live ETL ingestion throughput across all 5 sources, batch `p95` duration, invalid poison-pill isolation counters, live SQS Main & DLQ depth gauges, and FastAPI HTTP request/latency telemetry.*

![FocusShield Grafana Operations Dashboard](docs/agent-artifacts/m3-grafana-ops.png)

---

## Enterprise-to-AWS Open-Source Mapping

| Capability | Enterprise Reference Pattern | FocusShield Implementation | Why & Cost Impact |
| :--- | :--- | :--- | :--- |
| **Raw Log Landing** | Azure Blob Storage | **AWS S3** (LocalStack locally) | Serverless pay-per-use + 7-day lifecycle expiry (`~$0/mo`) |
| **File Arrival Events** | Azure Event Hub | **AWS SQS + DLQ** (`maxReceiveCount = 3`) | 1M free requests/mo, built-in retries & DLQ quarantine |
| **Columnar OLAP Store** | Azure Data Explorer (ADX / KQL) | **ClickHouse OSS** (`ReplacingMergeTree`) | Fast partition-pruned rollups + `FINAL` deduplication (`$0` license) |
| **Daily OLAP Pipeline** | Apache Airflow (Managed MWAA) | **Apache Airflow OSS** (`LocalExecutor`) | Saves `~$300/mo` vs. MWAA; testable pure-Python rollup engine |
| **Relational Serving** | Managed PostgreSQL | **PostgreSQL 16 OSS** | Indexed daily summaries populated via transactional `ON CONFLICT` |
| **Serving REST API** | Java Spring Boot | **Python 3.11 + FastAPI** (async `asyncpg`) | Typed Pydantic v2 contracts + interactive OpenAPI 3.1 / Swagger UI |
| **Analytics Frontend** | Custom Frontend Dashboard | **Vite + React 18 + TypeScript + Recharts** | Product UI decoupled from Grafana engineering dashboards |
| **Observability** | Logs + Metrics + Dashboards | **`structlog` JSON + Prometheus + Grafana** | Structured JSON logs (`batch_id`, `source`), PromQL alerts, `p95` panels |
| **Infra & Deployment** | Terraform + Helm + AKS + CI/CD | **Terraform + Helm v3 on Graviton `k3s` + GitHub Actions** | Avoids `~$73/mo` EKS + `~$32/mo` NAT GW; `~$0.07/hr` on-demand, `$0` torn down |

---

## Key Engineering Highlights

- **Zero Double-Counting (End-to-End Idempotency)**: `ClickHouse ReplacingMergeTree(ingested_at)` (`ORDER BY (event_date, source, device_id, event_id)`) + deterministic `uuid5` midnight UTC splitting + Airflow `FINAL` extraction + PostgreSQL `INSERT ... ON CONFLICT DO UPDATE`. Verified live in [`scripts/verify_m3_resilience.sh`](scripts/verify_m3_resilience.sh).
- **5 Heterogeneous Sources, Zero Schema Migrations**: OCSF-style canonical envelope (`RawActivityEvent` with extensible `metadata` JSON) plus an ETL-side adapter (`parse_raw_record_json()`) normalizing raw heartbeat pings from `chat-ping-mock` into intervals on ingest.
- **Two-Tier Poison-Pill Isolation**:
  - *Record-level bad rows*: Logged, counted in `focus_shield_etl_records_total{source, status="invalid"}`, and skipped so valid rows in the same batch still ingest.
  - *File-level corrupt payloads*: Left unacknowledged in SQS → retried 3× → automatically redriven to `focus-shield-ingest-dlq` with `focus_shield_etl_dlq_total` + `focus_shield_sqs_dlq_messages` alerts while healthy batches continue flowing.
- **Hybrid OLAP + OLTP Query Routing**: FastAPI serves daily trends and breakdowns from PostgreSQL (`asyncpg`) and deep raw session drill-downs from ClickHouse (`FINAL`), documented via Swagger UI (`/docs`).
- **Cloud-Parity & FinOps Discipline**: `boto3` auto-switches between LocalStack locally and EC2 IAM Instance Profile (`IMDSv2`, `hop_limit = 2`) in `k3s` with zero static AWS keys; EC2 `t4g.large` sized from empirical `docker stats` RSS (`~3.4 GiB` idle / `~4.5 GiB` under DAG burst); `$5/month` AWS Budget alert + one-command `make aws-down`.

---

## 5-Minute Local Quickstart (`$0/mo`)

### Prerequisites
- Docker Desktop (or Docker Engine + Compose v2)
- Python 3.11+ & [`uv`](https://docs.astral.sh/uv/) (for running unit tests / linters locally)
- Node.js 20+ (optional, for frontend dev server)
- Terraform >= 1.6 (optional, for `make verify-m4` / AWS deployment)

### Start the Full 9-Service Stack
```bash
git clone https://github.com/hungchingliu/focus-shield.git
cd focus-shield

# 1. Start LocalStack (S3/SQS), ClickHouse, PostgreSQL, ETL Worker, Airflow, FastAPI, Web UI, Prometheus, Grafana
make up

# 2. Run the full M3 verification suite (seeds all 5 sources, proves idempotency & DLQ routing, checks Prometheus/Grafana)
make verify-m3
```

### Local Service Endpoints

| Service | URL | Notes |
| :--- | :--- | :--- |
| **React Screen Time UI** | `http://localhost:3000` | Product analytics dashboard (proxies `/v1/*` & `/docs` to FastAPI) |
| **FastAPI Swagger UI** | `http://localhost:8000/docs` | Interactive OpenAPI 3.1 playground with pre-filled examples |
| **Grafana Ops Dashboard** | `http://localhost:3001` | Auto-provisioned `FocusShield DataHub Operations` (`admin` / `admin`) |
| **Apache Airflow UI** | `http://localhost:8080` | `daily_screentime_rollup` DAG (`admin` / `admin`) |
| **Prometheus UI** | `http://localhost:9090` | Live scrape targets & alert rules (`FocusShieldDlqNonEmpty`, etc.) |
| **ETL Worker Metrics** | `http://localhost:9101/metrics` | Raw Prometheus metrics exposition |

### Verification Commands
```bash
make lint        # ruff check . && mypy libs services (strict)
make test        # pytest across libs/contracts and all Python services (42 tests)
make ui-lint     # ESLint on services/web-ui
make ui-build    # TypeScript + Vite production build
make verify-m1   # S3 -> SQS -> ETL -> ClickHouse POC smoke test
make verify-m2   # Airflow rollup -> PostgreSQL -> FastAPI -> React UI check
make verify-m3   # 5 sources + ping adapter + duplicate idempotency + poison-pill & DLQ chaos
make verify-m4   # Terraform fmt/validate + Helm lint/template (25 K8s manifests) + CI YAML check
make down        # Stop local stack and clean volumes
```

For AWS `us-east-1` deployment (`make aws-up` / `make aws-down`), see the step-by-step operator guide in [`docs/RUNBOOK.md`](docs/RUNBOOK.md).

---

## Repository Structure

```text
focus-shield/
├── .github/workflows/
│   ├── ci.yml                    # 5-job CI: Python, React, Terraform, Helm+kubeconform, multi-arch GHCR
│   └── deploy-aws.yml            # Enterprise CD: OIDC + S3 lockfile Terraform + keyless SSM Helm deploy
├── .agents/skills/devlog-commit/ # Antigravity milestone closeout & artifact archiving skill
├── AGENTS.md                     # Repo boundaries, naming conventions & verification gates
├── Makefile                      # Unified dev, verify-m1..m4, aws-up & aws-down commands
├── libs/
│   └── contracts/                # Shared Pydantic v2 event, ping & API contracts (zero service imports)
├── services/
│   ├── generator/                # 5-source mock log generator CLI + Dockerfile
│   ├── etl-worker/               # SQS consumer, ping adapter, midnight splitter, ClickHouse sink + metrics
│   ├── airflow/                  # Decoupled rollup engine + daily_screentime_rollup DAG + Dockerfile
│   ├── api/                      # Async FastAPI serving layer (PostgreSQL + ClickHouse hybrid) + OpenAPI
│   └── web-ui/                   # Vite + React 18 + TypeScript + Recharts + Tailwind CSS + nginx
├── infra/
│   ├── local/                    # 9-service Docker Compose, LocalStack init, DDLs, Prometheus & Grafana
│   ├── terraform/                # AWS us-east-1 IaC (bootstrap OIDC/state + ephemeral S3/SQS/k3s stack)
│   └── helm/focus-shield/        # Self-contained Helm v3 chart deploying all 8 cloud workloads on k3s
├── scripts/                      # Executable milestone verification gates (verify_m1..m4)
└── docs/
    ├── SPEC.md                   # Authoritative architecture, schemas, API & observability spec
    ├── RUNBOOK.md                # GitHub Actions CD bootstrap + cost-controlled AWS bring-up/teardown
    ├── INTERVIEW_WALKTHROUGH.md  # 10-minute live demo script & senior system-design Q&A guide
    ├── adr/                      # Architecture Decision Records (ADR-0001, ADR-0002)
    ├── devlog/                   # Structured milestone engineering logs (M0-M5)
    └── agent-artifacts/          # Archived approved plans, walkthroughs & verification screenshots
```

---

## Documentation & AI Co-Development Trail (`M0`–`M5`)

Start here for architecture deep-dives and interview preparation:
- **System Specification**: [`docs/SPEC.md`](docs/SPEC.md)
- **AWS Cost & Operations Runbook**: [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
- **10-Minute Interview Demo & Q&A Guide**: [`docs/INTERVIEW_WALKTHROUGH.md`](docs/INTERVIEW_WALKTHROUGH.md)
- **Architecture Decision Records**: [`ADR-0001 (AWS + OSS Stack & Cost Model)`](docs/adr/0001-aws-oss-stack-and-cost-model.md) · [`ADR-0002 (Python FastAPI, Intervals & React UI)`](docs/adr/0002-python-fastapi-intervals-and-react-ui.md)
- **Agent Harness & Workflow**: [`AGENTS.md`](AGENTS.md) · [`.agents/skills/devlog-commit/SKILL.md`](.agents/skills/devlog-commit/SKILL.md)

### Milestone Archive

| Milestone | Scope | Devlog | Plan | Walkthrough |
| :--- | :--- | :--- | :--- | :--- |
| **M0** | Spec, ADRs, Agent Harness & Skill | [`m0-foundation.md`](docs/devlog/m0-foundation.md) | [`m0-plan.md`](docs/agent-artifacts/m0-plan.md) | — |
| **M1** | Local S3 → SQS → ETL → ClickHouse POC | [`m1-local-poc.md`](docs/devlog/m1-local-poc.md) | [`m1-plan.md`](docs/agent-artifacts/m1-plan.md) | [`m1-walkthrough.md`](docs/agent-artifacts/m1-walkthrough.md) |
| **M2** | Airflow Rollups, FastAPI & React Web UI | [`m2-olap-api-ui.md`](docs/devlog/m2-olap-api-ui.md) | [`m2-plan.md`](docs/agent-artifacts/m2-plan.md) | [`m2-walkthrough.md`](docs/agent-artifacts/m2-walkthrough.md) |
| **M3** | 5 Sources, Ping Adapter, Prometheus/Grafana & DLQ Chaos | [`m3-multisource-observability.md`](docs/devlog/m3-multisource-observability.md) | [`m3-plan.md`](docs/agent-artifacts/m3-plan.md) | [`m3-walkthrough.md`](docs/agent-artifacts/m3-walkthrough.md) |
| **M4** | AWS Terraform (`us-east-1`), Helm on `k3s`, CI/CD & Runbook | [`m4-aws-iac-cicd.md`](docs/devlog/m4-aws-iac-cicd.md) | [`m4-plan.md`](docs/agent-artifacts/m4-plan.md) | [`m4-walkthrough.md`](docs/agent-artifacts/m4-walkthrough.md) |
| **M5** | Portfolio `README.md`, Interview Guide & Diagram Polish | [`m5-portfolio-polish.md`](docs/devlog/m5-portfolio-polish.md) | [`m5-plan.md`](docs/agent-artifacts/m5-plan.md) | [`m5-walkthrough.md`](docs/agent-artifacts/m5-walkthrough.md) |
