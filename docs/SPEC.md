# FocusShield — Technical Specification (`SPEC.md`)

> **Status**: Complete (M0–M7 Delivered)
> **Scope**: End-to-end Kappa-Lite Hot + Cold Screen Time DataHub combining Redpanda/Kafka streaming alerts with an AWS + Open-Source OLAP/RDB/Airflow/FastAPI/React analytical pipeline, zero-ingress SSM plane separation, full observability, IaC (Terraform + Helm), and 2-stage OIDC CI/CD.
> **Companion Docs**: [`README.md`](../README.md) · [`docs/RUNBOOK.md`](RUNBOOK.md) · [`docs/INTERVIEW_WALKTHROUGH.md`](INTERVIEW_WALKTHROUGH.md)

---

## 1. System Overview & Architecture

FocusShield is an Apple Screen Time–style datahub built to mirror an enterprise threat-data hub architecture (raw object landing → event notification → ETL worker → columnar OLAP store → scheduled Airflow daily OLAP rollups → relational serving store → REST API + dashboard + observability) using **AWS** and **open-source** components at minimal hosting cost.

```mermaid
flowchart LR
    Gen["Log Generator (1-30d backfill)"] -->|"Upload .jsonl.gz"| S3["S3 Bucket: focus-shield-raw-logs"]
    Sim["Stream Sim / Collectors"] -->|"POST /v1/ingest/events (X-API-Key)"| API["FastAPI (API_MODE=query|ingest|all)"]
    API -->|"Produce (key=device_id)"| RP["Redpanda: focus_shield.events (3 partitions)"]
    RP -->|"Group A: Sliding Windows"| SW["Stream Worker (services/stream-worker)"]
    SW -.->|"Malformed"| RPDLQ["Kafka DLQ: focus_shield.events.dlq"]
    SW -->|"Idempotent Upsert"| PG[("PostgreSQL: focus_shield")]
    SW -->|"Publish Alert"| AT["Redpanda: focus_shield.alerts"]
    AT -->|"SSE Push"| API
    SW -->|"Group B: 30s / 50-event S3 Flush"| S3
    S3 -->|"ObjectCreated"| SQS["SQS Queue: focus-shield-ingest-queue"]
    SQS -.->|"After 3 failures"| DLQ["SQS DLQ: focus-shield-ingest-dlq"]
    SQS -->|"Poll, Validate, Split"| ETL["ETL Worker (services/etl-worker)"]
    ETL -->|"Batch Insert"| CH[("ClickHouse: focus_shield.raw_activity_events")]
    Airflow["Airflow DAG (daily_screentime_rollup)"] -->|"1. OLAP Rollup (FINAL)"| CH
    Airflow -->|"2. Idempotent Upsert"| PG
    API -->|"Trends, Summaries & Alerts"| PG
    API -->|"Deep Raw Drill-down"| CH
    UI["React Web UI (Read-Only App Plane)"] -->|"GET /v1/* + SSE"| API

    subgraph Obs["Observability Plane"]
        Prom["Prometheus"]
        Graf["Grafana Dashboards"]
        Logs["Structured JSON Logs"]
    end
    ETL -.->|"/metrics :9101"| Prom
    SW -.->|"/metrics :9102"| Prom
    API -.->|"/metrics :8000"| Prom
    Prom --> Graf
```

### Environment Parity

| Capability | Local Dev & Test (`infra/local/`) | AWS Cloud Demo (`infra/terraform/` + `infra/helm/`) |
| :--- | :--- | :--- |
| Cloud Region | `us-east-1` (emulated) | `ap-southeast-2` (AWS Free Plan default) / `us-east-1` (Paid Plan) |
| Raw Storage | LocalStack S3 | Managed AWS S3 (30-day lifecycle expiry) |
| File Event Bus | LocalStack SQS + DLQ | Managed AWS SQS + DLQ |
| Hot Stream Broker | Redpanda `v24.2.12` (Docker, `:19092`) | Redpanda `v24.2.12` (Helm StatefulSet on `k3s`, `384M` cap) |
| OLAP Store | ClickHouse (Docker) | ClickHouse OSS (Helm StatefulSet on `k3s`) |
| RDB Serving | PostgreSQL 16 (Docker) | PostgreSQL 16 (Helm StatefulSet on `k3s`) |
| Orchestrator | Apache Airflow 2.10 (`LocalExecutor`) | Apache Airflow 2.10 (Helm on `k3s`, NodePort `30080`) |
| Compute & Access | 11-service Docker Compose | Single EC2 (`m7i-flex.large` Free Plan / `t4g.large` Paid) + `k3s`, zero-ingress AWS SSM Port Forwarding |
| Observability | Prometheus + Grafana + `structlog` JSON | Prometheus + Grafana (NodePort `30030`) + `structlog` JSON |

---

## 2. Exact Resource Names & Conventions

All services MUST use these exact resource names (configurable via environment variables with these defaults):

- **S3 Raw Bucket**: `focus-shield-raw-logs`
- **S3 Object Key Format**: `raw/<source>/dt=YYYY-MM-DD/<batch_id>.jsonl.gz`
  - Example: `raw/ios-screentime-mock/dt=2026-12-14/batch-20261214T080000Z-a1b2c3d4.jsonl.gz`
- **SQS Main Queue**: `focus-shield-ingest-queue`
- **SQS Dead-Letter Queue**: `focus-shield-ingest-dlq` (`maxReceiveCount = 3`)
- **Redpanda / Kafka Topics (M7)**:
  - `focus_shield.events` (3 partitions, partitioned by `device_id`)
  - `focus_shield.events.dlq` (1 partition, malformed stream records)
  - `focus_shield.alerts` (1 partition, emitted alerts for live SSE fan-out)
- **Redpanda Consumer Groups (M7)**:
  - `focus-shield-alert-engine` (Hot Path sliding-window alerting)
  - `focus-shield-s3-archiver` (Kappa-Lite S3 Cold Path micro-batch bridge)
- **ClickHouse Database**: `focus_shield`
- **ClickHouse Raw Table**: `focus_shield.raw_activity_events`
- **PostgreSQL Database**: `focus_shield`
- **PostgreSQL Tables**:
  - `daily_device_summary`
  - `daily_category_summary`
  - `daily_app_summary`
  - `focus_alerts` (M7 real-time alert history, idempotent on `alert_id`)
- **Service Names (kebab-case for Docker/K8s/logs `service` field)**:
  - `focus-shield-generator`
  - `focus-shield-etl-worker`
  - `focus-shield-stream-worker`
  - `focus-shield-airflow`
  - `focus-shield-api`
  - `focus-shield-web-ui`
- **Prometheus Metric Prefix**: `focus_shield_`

---

## 3. Canonical Data Contracts (`libs/contracts/`)

All Python services share typed Pydantic v2 models from `focus_shield.contracts`.
**Boundary rule**: `libs/contracts/` depends only on `pydantic>=2.7` and standard library; it MUST NOT import from `services/*`.

### 3.1 Canonical Event Model (`RawActivityEvent`)

Events use an **interval representation** (`started_at`, `ended_at`, `duration_sec`) inside a unified canonical envelope with an extensible `metadata` dict so adding new sources requires zero ClickHouse schema migrations.

| Field | Type | Constraints / Description |
| :--- | :--- | :--- |
| `event_id` | `UUID` | Globally unique event identifier (dedup key). |
| `source` | `str` | Non-empty kebab-case source ID (M1: `ios-screentime-mock`; M3+: `macos-window-mock`, `browser-ext-mock`, `chat-ping-mock`, `calendar-mock`). |
| `device_id` | `str` | Stable device identifier (e.g., `iphone-15-pro`, `macbook-pro-14`). |
| `device_name` | `str` | Human-readable display name (e.g., `iPhone 15 Pro`). |
| `app_name` | `str` | App or activity name (e.g., `Instagram`, `YouTube`, `VS Code`, `Kindle`). |
| `title` | `str` | Window title, content theme, or activity detail (e.g., `Reels feed`, `FastAPI docs`). |
| `category` | `ActivityCategory` | Enum: `Social`, `Entertainment`, `Productivity`, `Communication`, `Reading`, `Utilities`, `Other`. |
| `started_at` | `datetime` | Timezone-aware UTC timestamp (ISO-8601). |
| `ended_at` | `datetime` | Timezone-aware UTC timestamp strictly greater than `started_at`. |
| `duration_sec` | `int` | Positive integer (`> 0`), matching `round((ended_at - started_at).total_seconds())` (max 86400 per single event). |
| `metadata` | `dict[str, Any]` | Optional source-specific attributes (default `{}`), persisted in ClickHouse as `metadata_json`. |

#### Example `.jsonl.gz` Line
```json
{
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "source": "ios-screentime-mock",
  "device_id": "iphone-15-pro",
  "device_name": "iPhone 15 Pro",
  "app_name": "YouTube",
  "title": "System Design Deep Dive",
  "category": "Entertainment",
  "started_at": "2026-12-14T13:00:00Z",
  "ended_at": "2026-12-14T13:24:30Z",
  "duration_sec": 1470,
  "metadata": {"pickups": 1, "profile": "normal"}
}
```

### 3.2 ETL Invariants

1. **Midnight UTC Splitting**: If an event spans UTC midnight (`started_at.date() != ended_at.date()`), `etl-worker` splits it at `00:00:00Z` into one segment per UTC day so daily rollups are exact. Each split segment gets a deterministic `event_id = uuid5(NAMESPACE_URL, f"{parent.event_id}:{segment_idx}")` so retries remain 100% idempotent.
2. **Future Ping Normalization**: If a future live source emits heartbeat pings (`app_name`, `observed_at`, `heartbeat_sec`), either the collector merges consecutive pings or `etl-worker` normalizes each ping into `[observed_at, observed_at + heartbeat_sec]` before writing to ClickHouse.
3. **Failure Isolation**:
   - **Record-level validation error**: Log structured warning with `batch_id`, `source`, and validation error; increment `focus_shield_etl_records_total{source, status="invalid"}`; continue processing valid records in the batch.
   - **File/transport-level failure** (corrupt gzip, S3 read failure, ClickHouse unavailable): Log structured error; do **not** delete SQS message so SQS retries up to `maxReceiveCount=3` and then routes to `focus-shield-ingest-dlq`.

---

## 4. Storage DDLs

### 4.1 ClickHouse (`focus_shield.raw_activity_events`)

Uses `ReplacingMergeTree(ingested_at)` for idempotent at-least-once ingestion.

```sql
CREATE DATABASE IF NOT EXISTS focus_shield;

CREATE TABLE IF NOT EXISTS focus_shield.raw_activity_events (
    event_date    Date,
    event_id      UUID,
    batch_id      String,
    source        LowCardinality(String),
    device_id     LowCardinality(String),
    device_name   String,
    app_name      LowCardinality(String),
    title         String,
    category      LowCardinality(String),
    started_at    DateTime64(3, 'UTC'),
    ended_at      DateTime64(3, 'UTC'),
    duration_sec  UInt32,
    metadata_json String,
    ingested_at   DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(event_date)
ORDER BY (event_date, source, device_id, event_id);
```

### 4.2 PostgreSQL (`focus_shield`)

Relational serving tables populated idempotently by the daily Airflow OLAP DAG.

```sql
CREATE TABLE IF NOT EXISTS daily_device_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    device_name         TEXT NOT NULL,
    total_duration_sec  BIGINT NOT NULL CHECK (total_duration_sec >= 0),
    session_count       INTEGER NOT NULL CHECK (session_count >= 0),
    unique_apps_count   INTEGER NOT NULL CHECK (unique_apps_count >= 0),
    top_category        TEXT NOT NULL,
    top_app             TEXT NOT NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id)
);

CREATE TABLE IF NOT EXISTS daily_category_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    category            TEXT NOT NULL,
    total_duration_sec  BIGINT NOT NULL CHECK (total_duration_sec >= 0),
    session_count       INTEGER NOT NULL CHECK (session_count >= 0),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id, category)
);

CREATE TABLE IF NOT EXISTS daily_app_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    device_name         TEXT NOT NULL,
    source              TEXT NOT NULL,
    app_name            TEXT NOT NULL,
    category            TEXT NOT NULL,
    total_duration_sec  BIGINT NOT NULL CHECK (total_duration_sec >= 0),
    session_count       INTEGER NOT NULL CHECK (session_count >= 0),
    avg_session_sec     INTEGER NOT NULL CHECK (avg_session_sec >= 0),
    peak_hour_utc       SMALLINT NOT NULL CHECK (peak_hour_utc BETWEEN 0 AND 23),
    sample_title        TEXT NOT NULL DEFAULT '',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id, source, app_name)
);

CREATE INDEX IF NOT EXISTS idx_daily_app_summary_date_cat
    ON daily_app_summary (metric_date, category);

CREATE TABLE IF NOT EXISTS focus_alerts (
    alert_id        UUID PRIMARY KEY,
    rule_id         TEXT NOT NULL,
    severity        TEXT NOT NULL,
    device_id       TEXT NOT NULL,
    device_name     TEXT NOT NULL,
    source          TEXT NOT NULL,
    title           TEXT NOT NULL,
    message         TEXT NOT NULL,
    window_sec      INTEGER NOT NULL CHECK (window_sec >= 0),
    observed_value  DOUBLE PRECISION NOT NULL CHECK (observed_value >= 0),
    threshold_value DOUBLE PRECISION NOT NULL CHECK (threshold_value >= 0),
    triggered_at    TIMESTAMPTZ NOT NULL,
    metadata_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_focus_alerts_triggered_at
    ON focus_alerts (triggered_at DESC);

CREATE INDEX IF NOT EXISTS idx_focus_alerts_device_rule
    ON focus_alerts (device_id, rule_id, triggered_at DESC);
```

> **Future Phase Extension**: When composite indices (e.g., daily Focus Score / Distraction Index) are introduced in a later phase, they will be added in a dedicated `daily_focus_indices` table without breaking any M1–M3 tables or APIs.

---

## 5. Airflow Daily & Backfill OLAP Pipeline (`daily_screentime_rollup`)

- **DAG ID**: `daily_screentime_rollup`
- **Schedule**: `15 0 * * *` (00:15 UTC daily, processes Airflow `ds`; supports typed Airflow UI `params` for single `metric_date`, `days` window, explicit `start_date`/`end_date`, or ClickHouse `auto_discover` + `lookback_hours`).
- **Tasks**:
  1. `resolve_target_dates`: Resolves `dag_run.conf` / UI `params` into an ordered list of UTC dates (including `auto_discover` querying ClickHouse `raw_activity_events` for recently ingested partitions).
  2. `rollup_dates_to_postgres`: Reuses one ClickHouse client and one PostgreSQL connection to run deduplicated (`FINAL`) extractions and atomic per-date transactional `INSERT ... ON CONFLICT (...) DO UPDATE` upserts across all target dates.
  3. `verify_rollup_quality`: Asserts for every rolled-up date that `SUM(daily_category_summary.total_duration_sec) == SUM(daily_device_summary.total_duration_sec) == SUM(daily_app_summary.total_duration_sec)` and zero negative rows exist.

### Reference ClickHouse Rollup Query (App Summary)
```sql
SELECT
    event_date                                       AS metric_date,
    device_id,
    anyLast(device_name)                             AS device_name,
    source,
    app_name,
    anyLast(category)                                AS category,
    sum(duration_sec)                                AS total_duration_sec,
    count()                                          AS session_count,
    toInt32(round(avg(duration_sec)))                AS avg_session_sec,
    toInt16(topK(1)(toHour(started_at))[1])          AS peak_hour_utc,
    anyLast(title)                                   AS sample_title
FROM focus_shield.raw_activity_events FINAL
WHERE event_date = toDate(%(metric_date)s)
GROUP BY event_date, device_id, source, app_name;
```

---

## 6. REST API Specification (`services/api` — FastAPI)

- **Base URL**: `/v1` (OpenAPI docs at `/docs`, health at `/health` & `/ready`, metrics at `/metrics`).
- **Modular Plane Support (`API_MODE=query|ingest|all`)**: `POST /v1/ingest/events` lives in an isolated router (`ingest.py`) with zero database dependencies and is blocked (`403 Forbidden`) by App Plane Nginx on `:80`.
- **Query Routing (Hybrid)**:
  - Trends, category breakdowns, daily app summaries, and alert history → **PostgreSQL** (`asyncpg`).
  - Raw interval session drill-down → **ClickHouse** (partition-pruned by `event_date`, deduplicated with `FINAL`).
  - Live alerts push → **Redpanda (`focus_shield.alerts`)** over Server-Sent Events (`text/event-stream`).

| Method & Path | Plane / Store | Query / Auth Parameters | Purpose / UI Widget |
| :--- | :--- | :--- | :--- |
| `GET /health` | App & Ops | — | Liveness probe (`{"status": "ok"}`) |
| `GET /ready` | App & Ops / PG + CH | — | Readiness probe verifying DB connections (skips DBs in `API_MODE=ingest`) |
| `GET /metrics` | Ops | — | Prometheus exposition format |
| `GET /v1/devices` | App / PG | — | List known devices for filter dropdown |
| `GET /v1/trends/daily` | App / PG | `from`, `to` (YYYY-MM-DD), `device_id` (opt) | **Line Chart**: daily total screen time & session count |
| `GET /v1/breakdown/categories` | App / PG | `from`, `to`, `device_id` (opt) | **Bar Chart**: screen time by category across range |
| `GET /v1/breakdown/apps` | App / PG | `date` (YYYY-MM-DD), `device_id` (opt), `category` (opt), `limit`, `offset` | **Drill-down Table**: daily app/activity rollup rows |
| `GET /v1/drilldown/events` | App / CH | `date` (YYYY-MM-DD), `device_id` (opt), `app_name` (opt), `category` (opt), `limit` (max 200), `offset` | **Raw Session Drawer**: individual interval sessions |
| `GET /v1/alerts` | App / PG | `device_id`, `rule_id`, `severity`, `limit` (opt) | **Live Alerts Panel**: persisted Hot Path alerts |
| `GET /v1/stream/alerts` | App / Redpanda | SSE (`text/event-stream`, unbuffered) | **Live Alerts Panel**: sub-second live alert push |
| `POST /v1/ingest/events` | **Private Ingest** / Redpanda | Header `X-API-Key` (blocked `403` on App Plane `:80`) | **Hot Path Ingest**: validates & publishes raw events (`202 Accepted`) |

### Error Envelope
All `4xx`/`5xx` API errors return a consistent JSON shape:
```json
{
  "error": {
    "code": "INVALID_DATE_RANGE",
    "message": "'from' date must be on or before 'to' date."
  }
}
```

---

## 7. React Web UI (`services/web-ui/`)

- **Stack**: Vite + React 18 + TypeScript + Recharts + Tailwind CSS.
- **v1 Scope (M2/M3 — Simple & Focused)**:
  1. **Filter Bar**: Date range selector (`7d`, `14d`, `30d`, custom) + Device selector.
  2. **KPI Cards**: Total Screen Time, Daily Average, Top Category, Top App.
  3. **Line Chart**: Daily screen time trend (`GET /v1/trends/daily`); clicking a data point selects that date for the table below.
  4. **Bar Chart**: Category duration breakdown (`GET /v1/breakdown/categories`); clicking a bar filters the drill-down table by category.
  5. **Drill-Down Table**: Daily apps & activities (`GET /v1/breakdown/apps`) with expandable row / drawer showing raw ClickHouse interval sessions (`GET /v1/drilldown/events`).
  6. **Live Streaming Alerts Panel (M7)**: Strictly read-only feed loading `GET /v1/alerts` and subscribing to `GET /v1/stream/alerts` (SSE) with live connection status badge and severity pills.
- **Separation of Concerns**:
  - **React Web UI** = end-user Screen Time product analytics.
  - **Grafana** = engineering observability & pipeline ops (throughput, latency, DLQ depth, errors).

---

## 8. Observability Contract

### 8.1 Structured JSON Logging (`structlog`)
Every Python service emits newline-delimited JSON to `stdout` (never bare `print()`). Required keys on every log line:
- `timestamp` (UTC ISO-8601)
- `level` (`info`, `warning`, `error`)
- `service` (e.g., `focus-shield-etl-worker`)
- `event` (short snake_case event name, e.g., `batch_ingested`, `record_validation_failed`)
- `batch_id` (string or `null` when not applicable)
- `source` (string or `null` when not applicable)

### 8.2 Prometheus Metrics
- `focus_shield_etl_batches_total{source, status}` (`success` | `failed`)
- `focus_shield_etl_records_total{source, status}` (`ingested` | `invalid`)
- `focus_shield_etl_dlq_total{source, reason}`
- `focus_shield_etl_batch_duration_seconds{source}` (Histogram)
- `focus_shield_api_requests_total{method, path, status_code}`
- `focus_shield_api_request_duration_seconds{method, path}` (Histogram)
- `focus_shield_stream_events_consumed_total{group, source, status}` (M7)
- `focus_shield_stream_alerts_fired_total{rule_id, severity}` (M7)
- `focus_shield_stream_dlq_total{group, reason}` (M7)
- `focus_shield_stream_consumer_lag{group, topic, partition}` (M7 Gauge)
- `focus_shield_stream_s3_flushes_total{status}` (M7)

---

## 9. Milestones & Executable Acceptance Gates

| Milestone | Scope | Acceptance Gate |
| :--- | :--- | :--- |
| **M0** | `docs/SPEC.md`, ADRs, `.agents/skills/devlog-commit`, `AGENTS.md`, `pyproject.toml`, `Makefile`, `.gitignore` | Clean repo structure + M0 devlog + archived plan |
| **M1** | `libs/contracts`, `infra/local` (LocalStack S3/SQS/DLQ + ClickHouse), `services/generator` (1 source: `ios-screentime-mock`), `services/etl-worker` | `ruff check . && mypy libs services && pytest` + `make up && scripts/verify_m1_poc.sh` exits `0` |
| **M2** | PostgreSQL + Airflow (`daily_screentime_rollup` DAG) + FastAPI (`services/api`) + simple React UI (`services/web-ui`) | `scripts/verify_m2_olap_api.sh` verifies Airflow rollup → Postgres → FastAPI → React build passes |
| **M3** | Multi-source expansion (5 mock sources) + Prometheus & Grafana Ops dashboards + idempotency & DLQ chaos test | `scripts/verify_m3_resilience.sh` proves duplicate batch = 0 double-counting and poison pill → DLQ + metrics |
| **M4** | AWS `us-east-1` Terraform (S3, SQS/DLQ, IAM, EC2 Graviton `k3s`, \$5 budget alert) + Helm charts + GitHub Actions CI/CD + `docs/RUNBOOK.md` | `terraform validate`, `helm lint`, CI green, live demo bring-up & clean `make aws-down` |
| **M5** | Portfolio README, architecture visuals, curated `docs/devlog/` & `docs/agent-artifacts/` | Interview-ready walkthrough package |
| **M6** | Flexible 30-day realistic backfill CLI, range/`auto_discover` Airflow rollups with typed UI `params`, opt-in K8s `CronJob`, SQS drain wait in CD | `make lint && make test` + `scripts/verify_m6_backfill.sh` (`30` dates reconciled) + `scripts/verify_m4_iac.sh` |
| **M7** | Redpanda (Kafka) Kappa-Lite Hot + Cold streaming (`services/stream-worker`), `focus_alerts`, modular `API_MODE`, read-only App Plane SSE & `LiveAlertsPanel`, Hot Path Grafana panels & `ADR-0005` | `make lint && make test` (58 tests) + React `lint`/`build` + `scripts/verify_m7_streaming.sh` (`403`, SSE, DLQ, S3 bridge, Prometheus) + `scripts/verify_m4_iac.sh` |
