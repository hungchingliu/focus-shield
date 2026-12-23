# FocusShield — Event-Driven Hot + Cold Screen Time DataHub

[![CI/CD](https://github.com/hungchingliu/focus-shield/actions/workflows/ci.yml/badge.svg)](https://github.com/hungchingliu/focus-shield/actions/workflows/ci.yml)

**FocusShield** is an end-to-end **Kappa-Lite Hot + Cold** Screen Time analytics DataHub built to mirror a production multi-source telemetry & threat-data hub architecture — combining a **sub-second Redpanda/Kafka streaming alert path (Hot Path)** with a **durable S3 → SQS → ClickHouse → Airflow → PostgreSQL analytical lake & serving path (Cold Path)**, **strict App Plane vs. Ops/Dev Plane isolation over Zero-Ingress AWS SSM Port Forwarding**, **Prometheus/Grafana observability**, and **2-stage OIDC GitHub Actions Terraform + Helm CI/CD** (`$0/mo` locally; AWS Free Plan credits in `ap-southeast-2` or `~$0.14` per 2-hour Paid Plan demo; `$0/mo` after teardown).

Every milestone (`M0`–`M9`) was co-developed with **Antigravity** using spec-first design, ADRs, Planning gates, automated verification scripts, and archived engineering artifacts in [`docs/devlog/`](docs/devlog/) and [`docs/agent-artifacts/`](docs/agent-artifacts/).

---

## Architecture Overview (Kappa-Lite Hot + Cold)

```mermaid
flowchart LR
    subgraph Producers["Producers (Mock + Real M8 Edge Collectors)"]
        Bulk["Batch Backfill CLI (1-30d realistic)"]
        Live["macOS Edge Collector + Chrome MV3 / Stream Sim"]
    end

    subgraph HotPath["Hot Streaming Path (Sub-Second — Redpanda / Kafka)"]
        Ingest["Private Ingest API (POST /v1/ingest/events, X-API-Key)"]
        RP["Redpanda (Kafka Protocol: focus_shield.events, 3 partitions)"]
        RPDLQ["Kafka DLQ (focus_shield.events.dlq)"]
        AE["Stream Worker Group A: Alert Engine (Sliding Windows)"]
        S3Arch["Stream Worker Group B: S3 Cold Archiver (30s / 50 events)"]
        AlertsTopic["Kafka Topic (focus_shield.alerts)"]

        Live -->|"HTTPS + X-API-Key"| Ingest
        Ingest -->|"Key = device_id"| RP
        RP --> AE
        RP --> S3Arch
        AE -.->|"Malformed JSON"| RPDLQ
        AE -->|"Publish Alert"| AlertsTopic
    end

    subgraph ColdPath["Cold Analytical Path (S3 -> SQS -> ClickHouse -> Airflow)"]
        S3B["S3: focus-shield-raw-logs (.jsonl.gz, 30d lifecycle)"]
        SQS["SQS: focus-shield-ingest-queue"]
        DLQ["SQS DLQ: focus-shield-ingest-dlq"]
        ETL["ETL Worker (Ping Adapter, Validate, Midnight Split)"]
        CH[("ClickHouse: raw_activity_events (ReplacingMergeTree)")]
        AF["Airflow DAG: daily_screentime_rollup (auto_discover & range)"]

        Bulk -->|"Upload .jsonl.gz"| S3B
        S3Arch -->|"Kappa-Lite Bridge"| S3B
        S3B -->|"ObjectCreated"| SQS
        SQS -.->|"After 3 retries"| DLQ
        SQS -->|"Poll & Delete"| ETL
        ETL -->|"GetObject"| S3B
        ETL -->|"Batch Insert"| CH
        AF -->|"1. Deduplicated FINAL Rollup"| CH
    end

    subgraph Serving["Serving & Strict Read-Only App Plane (:80)"]
        PG[("PostgreSQL 16: daily_*_summary + focus_alerts")]
        API["FastAPI (API_MODE=query|ingest|all)"]
        UI["React Web UI + LiveAlertsPanel (Nginx blocks /v1/ingest 403)"]

        AE -->|"Idempotent Upsert"| PG
        AF -->|"2. Transactional Upsert"| PG
        AlertsTopic -->|"SSE Push"| API
        API -->|"Trends, Breakdowns & Alerts"| PG
        API -->|"Raw Session Drill-Down"| CH
        UI -->|"GET /v1/* + SSE /v1/stream/alerts"| API
    end

    subgraph Ops["Private Ops & Dev Plane (Isolated NodePorts via SSM)"]
        Prom["Prometheus (:9090 + Alert Rules)"]
        Graf["Grafana Ops Dashboard (:3001 / NodePort 30030)"]

        ETL -.->|"/metrics :9101"| Prom
        AE -.->|"/metrics :9102"| Prom
        API -.->|"/metrics :8000"| Prom
        Prom --> Graf
    end
```

---

## Strict Plane Separation & Zero-Ingress Security

On AWS (`k3s`), `focus-shield-k3s-sg` opens **zero public inbound ports** by default (`admin_cidr = ""`). All access flows through encrypted **AWS SSM Port Forwarding** split cleanly across two planes:

| Plane | SSM Tunnel Command | Exposed Endpoints | Security Boundary |
| :--- | :--- | :--- | :--- |
| **App Plane** *(Read-Only)* | `AWS_PROFILE=focus-shield make aws-tunnel` | React Web UI (`http://localhost:8080/`), `GET /v1/*`, `GET /v1/stream/alerts` (SSE) | Traefik `:80` → Nginx explicitly rejects `POST /v1/ingest/*` (`403`) and never routes Airflow, Grafana, or Swagger |
| **Ops & Dev Plane** *(Private)* | `AWS_PROFILE=focus-shield make aws-tunnel-ops` | Airflow (`:8081` → NodePort `30080`), Grafana (`:3001` → `30030`), Private FastAPI / Swagger / Ingest (`:8000` → `30088`) | Isolated NodePorts — never exposed on `:80`; `POST /v1/ingest/events` requires `X-API-Key` |

---

## Live Previews (Product UI vs. Engineering Ops)

FocusShield enforces a clean separation of concerns between **end-user product analytics** (`services/web-ui`) and **engineering pipeline observability** (`Prometheus` + `Grafana`).

### 1. Screen Time Analytics Web UI (`http://localhost:3000` local / `http://localhost:8080` AWS tunnel)
*Interactive 7D/14D/30D/custom date filters, KPI cards, live SSE **Streaming Alerts** feed (`doomscrolling_streak`, `ping_burst`, `late_night_guard`), clickable daily trend chart, category bar chart, daily app table (PostgreSQL), and raw interval session drill-down drawer (ClickHouse `FINAL`).*

![FocusShield React Screen Time Dashboard](docs/agent-artifacts/m2-dashboard.png)

### 2. DataHub Operations Dashboard (`http://localhost:3001`)
*Auto-provisioned Grafana Ops dashboard powered by Prometheus: Cold Path ETL throughput across all 5 sources, batch `p95` duration, invalid poison-pill counters, live SQS Main & DLQ depth gauges, FastAPI latency `p95`, plus Hot Path Redpanda events consumed, alerts fired, consumer lag, stream DLQ, and S3 Cold Archiver flushes.*

![FocusShield Grafana Operations Dashboard](docs/agent-artifacts/m3-grafana-ops.png)

---

## Enterprise-to-AWS Open-Source Mapping

| Capability | Enterprise Reference Pattern | FocusShield Implementation | Why & Cost Impact |
| :--- | :--- | :--- | :--- |
| **Raw Log Landing** | Azure Blob Storage | **AWS S3** (LocalStack locally) | Serverless pay-per-use + 30-day lifecycle expiry (`~$0/mo`) |
| **File Arrival Events** | Azure Event Hub | **AWS SQS + DLQ** (`maxReceiveCount = 3`) | 1M free requests/mo, built-in retries & DLQ quarantine |
| **Real-Time Event Stream** | Apache Kafka / AWS MSK | **Redpanda OSS** (`v24.2.12`, Kafka API) | 100% Kafka protocol (`aiokafka`, partitions, lag, DLQ), no JVM/ZooKeeper (`$0` vs. `~$150+/mo` MSK) |
| **Columnar OLAP Store** | Azure Data Explorer (ADX / KQL) | **ClickHouse OSS** (`ReplacingMergeTree`) | Fast partition-pruned rollups + `FINAL` deduplication (`$0` license) |
| **OLAP Rollups & Backfill** | Apache Airflow (Managed MWAA) | **Apache Airflow 2.10 OSS** (`LocalExecutor`) | Range & ClickHouse `auto_discover` rollups; saves `~$300/mo` vs. MWAA |
| **Relational Serving** | Managed PostgreSQL | **PostgreSQL 16 OSS** | Indexed daily summaries (`daily_*_summary`) + durable `focus_alerts` |
| **Serving & Ingest API** | Java Spring Boot | **Python 3.11 + FastAPI** (`API_MODE=query\|ingest\|all`) | Typed Pydantic v2 contracts, OpenAPI 3.1, SSE push, split-ready ingest plane |
| **Analytics Frontend** | Custom Frontend Dashboard | **Vite + React 18 + TypeScript + Recharts** | Strictly read-only App Plane UI decoupled from Grafana ops |
| **Observability** | Logs + Metrics + Dashboards | **`structlog` JSON + Prometheus + Grafana** | Structured JSON logs (`batch_id`, `source`), PromQL alerts, `p95` & lag panels |
| **Infra & Deployment** | Terraform + Helm + EKS/AKS + CI/CD | **Terraform + Helm v3 on `k3s` + 2-Stage OIDC GitHub Actions** | Zero-ingress SSM, no `~$73/mo` EKS / `~$32/mo` NAT GW; `$0` on AWS Free Plan (`m7i-flex.large`) or `~$0.067/hr` (`t4g.large`) |

---

## Key Engineering Highlights

- **Kappa-Lite Hot + Cold Streaming (`M7`)**: Live events publish to Redpanda (`focus_shield.events`, 3 partitions keyed by `device_id`) and fan out to two independent consumer groups: **Group A (`focus-shield-alert-engine`)** evaluates sliding-window behavioral rules with 15-min cooldowns and pushes sub-second alerts to PostgreSQL + React via **SSE**; **Group B (`focus-shield-s3-archiver`)** flushes `.jsonl.gz` batches every 30s/50 events into S3, automatically feeding the Cold Path with zero dual-write drift.
- **Flexible 30-Day Backfills & `auto_discover` Rollups (`M6`)**: Generator supports `--days 30`, `--start-date`/`--end-date`, and deterministic `--profile realistic` (weekday vs. weekend traffic variance + Wednesday midnight crossover). Airflow supports typed UI Trigger `params` (`days`, `start_date`/`end_date`, `auto_discover` discovering dirty ClickHouse partitions), while bulk historical backfills drop straight into S3 to avoid triggering false real-time alerts.
- **Zero Double-Counting (End-to-End Idempotency)**: `ClickHouse ReplacingMergeTree(ingested_at)` + deterministic `uuid5` midnight UTC splitting + Airflow `FINAL` extraction + PostgreSQL `ON CONFLICT DO UPDATE` (and `ON CONFLICT (alert_id) DO NOTHING` on `focus_alerts`).
- **5 Heterogeneous Sources, Zero Schema Migrations**: OCSF-style canonical envelope (`RawActivityEvent` with extensible `metadata` JSON) plus ETL/stream ping normalization (`parse_raw_record_json()`).
- **Two-Tier Poison-Pill Isolation**: Record-level bad rows increment `focus_shield_etl_records_total{status="invalid"}` while valid rows succeed; corrupt files redrive to SQS DLQ (`focus-shield-ingest-dlq`) and malformed stream records route to Kafka DLQ (`focus_shield.events.dlq`).
- **Real macOS, Chrome & iPhone Telemetry Collectors (`M8`–`M9`)**: Privacy-first local Edge Hub (`services/collector/` + Chrome Manifest V3 `services/browser-ext/`) holding **zero cloud secrets in Chrome**, hashing window titles (`sha256`), stripping URLs to domain-only, ignoring Incognito/denylisted apps, suppressing generic `"Google Chrome"` macOS intervals when `browser-ext` is active, syncing real **iPhone Screen Time (`ios-screentime`)** via safe temp-snapshot reads of macOS `knowledgeC.db` (excluding local Mac rows via `ZSOURCE.ZDEVICEID IS NOT NULL` + incremental watermarks), buffering durably in SQLite WAL, and shipping via `HybridTransport` (live Hot Path HTTP + `$0/mo` write-only S3 Cold Path fallback). Paired with opt-in split `focus-shield-ingest` (`API_MODE=ingest`, zero DB secrets) + outbound-only `cloudflared` Zero-Trust Tunnel keeping EC2 Security Groups at **0 inbound rules**.
- **Modular `API_MODE=query|ingest|all` & Zero-Ingress FinOps**: `POST /v1/ingest/events` lives in an isolated router with zero database dependencies and is blocked (`403`) on App Plane `:80`. AWS deployments use 2-stage human-approved OIDC Terraform + keyless SSM Helm deploys (`action: up` / `deploy-app` / `down`).

---

## 5-Minute Local Quickstart (`$0/mo`)

### Prerequisites
- Docker Desktop (or Docker Engine + Compose v2)
- Python 3.11+ & [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+ (optional, for frontend dev server)
- Terraform >= 1.6 (optional, for `make verify-m4` / AWS deployment)

### Start the Full 11-Service Local Stack
```bash
git clone https://github.com/hungchingliu/focus-shield.git
cd focus-shield

# 1. Start LocalStack (S3/SQS), ClickHouse, PostgreSQL, Redpanda, ETL Worker, Stream Worker,
#    Airflow, FastAPI, Web UI, Prometheus, and Grafana
make up

# 2. Seed 30 days of realistic 5-source data + trigger Airflow auto_discover rollup (M6)
make seed-backfill

# 3. Fire a live Hot Path streaming burst and watch SSE alerts pop up at http://localhost:3000 (M7)
make stream-demo
```

### Local Service Endpoints

| Service | URL | Notes |
| :--- | :--- | :--- |
| **React Screen Time UI** | `http://localhost:3000` | Read-only App Plane UI (`POST /v1/ingest/*` returns `403`) |
| **FastAPI Swagger / Private API** | `http://localhost:8000/docs` | OpenAPI 3.1 playground + private `POST /v1/ingest/events` |
| **Grafana Ops Dashboard** | `http://localhost:3001` | Auto-provisioned `FocusShield DataHub Operations` (`admin` / `admin`) |
| **Apache Airflow UI** | `http://localhost:8080` | `daily_screentime_rollup` DAG with typed Trigger params (`admin` / `admin`) |
| **Prometheus UI** | `http://localhost:9090` | Live scrape targets & alert rules (Cold + Hot Path) |
| **ETL / Stream Worker Metrics** | `:9101/metrics` · `:9102/metrics` | Raw Prometheus exposition endpoints |

### Verification Commands
```bash
make lint          # ruff check . && mypy libs services (strict)
make test          # pytest across libs/contracts and all 6 Python services
make ui-lint       # ESLint on services/web-ui
make ui-build      # TypeScript + Vite production build
make ext-lint      # ESLint on Chrome MV3 extension (services/browser-ext)
make ext-test      # Unit tests for Chrome MV3 domain & privacy filters
make ext-build     # Build Chrome MV3 unpacked bundle (services/browser-ext/dist)
make seed-backfill # 30-day realistic backfill + SQS drain + Airflow auto_discover rollup
make stream-demo   # Fire doomscrolling, ping_burst & late_night alerts into Redpanda Hot Path
make verify-m1     # S3 -> SQS -> ETL -> ClickHouse POC smoke test
make verify-m2     # Airflow rollup -> PostgreSQL -> FastAPI -> React UI check
make verify-m3     # 5 sources + ping adapter + duplicate idempotency + poison-pill & DLQ chaos
make verify-m4     # Terraform fmt/validate + Helm lint/template (default + split 3-plane) + CI/CD check
make verify-m6     # 30-day realistic backfill -> ClickHouse -> Airflow auto_discover -> FastAPI check
make verify-m7     # Read-only App Plane 403 + Redpanda live SSE alerts + Kafka DLQ + S3 bridge + Prometheus
make verify-m8     # Real macOS + Chrome collector loopback auth, privacy, live alerts & S3 fallback E2E
make verify-m9     # Real iOS knowledgeC.db sync, Mac exclusion, live doomscrolling alert & ClickHouse E2E
make down          # Stop local stack and clean volumes
```

For zero-ingress AWS deployment (2-stage GitHub Actions CD + `make aws-tunnel` / `make aws-tunnel-ops` + `action: down`), see [`docs/RUNBOOK.md`](docs/RUNBOOK.md).

---

## Repository Structure

```text
focus-shield/
├── .github/workflows/
│   ├── ci.yml                    # 6-job CI: Python, React, Chrome Ext, Terraform, Helm+kubeconform, GHCR
│   └── deploy-aws.yml            # 2-stage approved CD: OIDC + S3 lockfile Terraform + keyless SSM Helm + 30d seed
├── .agents/skills/devlog-commit/ # Antigravity milestone closeout & artifact archiving skill
├── AGENTS.md                     # Repo boundaries, naming conventions & verification gates
├── Makefile                      # Unified dev, collector, ext, backfill, stream-demo, verify-m1..m8 & SSM commands
├── libs/
│   └── contracts/                # Shared Pydantic v2 event, ping, streaming & API contracts (zero service imports)
├── services/
│   ├── collector/                # macOS Edge Collector (NSWorkspace/idle, SQLite WAL spool, HTTP/S3/Hybrid, loopback)
│   ├── browser-ext/              # Google Chrome Manifest V3 extension (domain-only, zero cloud secrets)
│   ├── generator/                # 5-source backfill CLI (1-365d, realistic) + live stream burst simulator
│   ├── etl-worker/               # Cold Path SQS consumer, ping adapter, midnight splitter, ClickHouse sink + metrics
│   ├── stream-worker/            # Hot Path Redpanda worker (Group A Alert Engine + Group B S3 Cold Archiver)
│   ├── airflow/                  # Decoupled range/auto_discover rollup engine + daily_screentime_rollup DAG
│   ├── api/                      # Async FastAPI (API_MODE=query|ingest|all): Postgres, ClickHouse, SSE & Ingest
│   └── web-ui/                   # Vite + React 18 + TypeScript + Recharts + LiveAlertsPanel (SSE) + read-only nginx
├── infra/
│   ├── local/                    # 11-service Docker Compose, LocalStack init, DDLs, Redpanda, Prometheus & Grafana
│   ├── terraform/                # AWS IaC (bootstrap OIDC/state + zero-ingress S3/SQS/k3s + write-only collector IAM)
│   └── helm/focus-shield/        # Helm v3 chart (10 workloads + opt-in split ingest gateway & Zero-Trust cloudflared)
├── scripts/                      # Executable milestone verification gates (verify_m1..m4, m6, m7, m8)
└── docs/
    ├── SPEC.md                   # Authoritative architecture, schemas, streaming, API & observability spec
    ├── RUNBOOK.md                # GitHub Actions CD bootstrap, SSM tunnels, 30d backfill, stream demo & M8 collectors
    ├── INTERVIEW_WALKTHROUGH.md  # 10-minute live demo script & senior system-design Q&A guide
    ├── adr/                      # Architecture Decision Records (ADR-0001, ADR-0002, ADR-0005, ADR-0006)
    ├── devlog/                   # Structured milestone engineering logs (M0-M8)
    └── agent-artifacts/          # Archived approved plans, walkthroughs & verification screenshots
```

---

## Documentation & AI Co-Development Trail (`M0`–`M8`)

- **System Specification**: [`docs/SPEC.md`](docs/SPEC.md)
- **AWS Operations & FinOps Runbook**: [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
- **10-Minute Interview Demo & Q&A Guide**: [`docs/INTERVIEW_WALKTHROUGH.md`](docs/INTERVIEW_WALKTHROUGH.md)
- **Architecture Decision Records**:
  - [`ADR-0001 (AWS + OSS Stack & Cost Model)`](docs/adr/0001-aws-oss-stack-and-cost-model.md)
  - [`ADR-0002 (Python FastAPI, Intervals & React UI)`](docs/adr/0002-python-fastapi-intervals-and-react-ui.md)
  - [`ADR-0005 (Kappa-Lite Redpanda Streaming & Modular API_MODE)`](docs/adr/0005-kappa-lite-redpanda-streaming.md)
  - [`ADR-0006 (Zero-Ingress Edge Collectors & Split Ingest Gateway)`](docs/adr/0006-zero-ingress-edge-collectors.md)
- **Agent Harness & Workflow**: [`AGENTS.md`](AGENTS.md) · [`.agents/skills/devlog-commit/SKILL.md`](.agents/skills/devlog-commit/SKILL.md)

### Milestone Archive

| Milestone | Scope | Devlog | Plan | Walkthrough |
| :--- | :--- | :--- | :--- | :--- |
| **M0** | Spec, ADRs, Agent Harness & Skill | [`m0-foundation.md`](docs/devlog/m0-foundation.md) | [`m0-plan.md`](docs/agent-artifacts/m0-plan.md) | — |
| **M1** | Local S3 → SQS → ETL → ClickHouse POC | [`m1-local-poc.md`](docs/devlog/m1-local-poc.md) | [`m1-plan.md`](docs/agent-artifacts/m1-plan.md) | [`m1-walkthrough.md`](docs/agent-artifacts/m1-walkthrough.md) |
| **M2** | Airflow Rollups, FastAPI & React Web UI | [`m2-olap-api-ui.md`](docs/devlog/m2-olap-api-ui.md) | [`m2-plan.md`](docs/agent-artifacts/m2-plan.md) | [`m2-walkthrough.md`](docs/agent-artifacts/m2-walkthrough.md) |
| **M3** | 5 Sources, Ping Adapter, Prometheus/Grafana & DLQ Chaos | [`m3-multisource-observability.md`](docs/devlog/m3-multisource-observability.md) | [`m3-plan.md`](docs/agent-artifacts/m3-plan.md) | [`m3-walkthrough.md`](docs/agent-artifacts/m3-walkthrough.md) |
| **M4** | AWS Terraform, Helm on `k3s`, CI/CD & Runbook | [`m4-aws-iac-cicd.md`](docs/devlog/m4-aws-iac-cicd.md) | [`m4-plan.md`](docs/agent-artifacts/m4-plan.md) | [`m4-walkthrough.md`](docs/agent-artifacts/m4-walkthrough.md) |
| **M5** | Portfolio `README.md`, Interview Guide & Diagram Polish | [`m5-portfolio-polish.md`](docs/devlog/m5-portfolio-polish.md) | [`m5-plan.md`](docs/agent-artifacts/m5-plan.md) | [`m5-walkthrough.md`](docs/agent-artifacts/m5-walkthrough.md) |
| **M6** | 30-Day Realistic Backfill, Range/`auto_discover` Rollups & Opt-In CronJob | [`m6-backfill-range-rollups.md`](docs/devlog/m6-backfill-range-rollups.md) | [`m6-plan.md`](docs/agent-artifacts/m6-plan.md) | [`m6-walkthrough.md`](docs/agent-artifacts/m6-walkthrough.md) |
| **M7** | Kappa-Lite Redpanda Streaming Alerts, S3 Archiver, Modular `API_MODE` & Live SSE UI | [`m7-streaming-redpanda.md`](docs/devlog/m7-streaming-redpanda.md) | [`m7-plan.md`](docs/agent-artifacts/m7-plan.md) | [`m7-walkthrough.md`](docs/agent-artifacts/m7-walkthrough.md) |
| **M8** | Real macOS + Chrome MV3 Collectors, Zero-Ingress Edge Hub & Split Ingest Gateway | [`m8-real-collectors.md`](docs/devlog/m8-real-collectors.md) | [`m8-plan.md`](docs/agent-artifacts/m8-plan.md) | [`m8-walkthrough.md`](docs/agent-artifacts/m8-walkthrough.md) |
| **M9** | Real iPhone Screen Time (`ios-screentime`) via macOS `knowledgeC.db` & Incremental Watermark Sync | [`m9-ios-screentime.md`](docs/devlog/m9-ios-screentime.md) | [`m9-plan.md`](docs/agent-artifacts/m9-plan.md) | [`m9-walkthrough.md`](docs/agent-artifacts/m9-walkthrough.md) |
