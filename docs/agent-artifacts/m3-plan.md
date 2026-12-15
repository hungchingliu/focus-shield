# Milestone 3 (M3) Implementation Plan — Multi-Source Expansion, Prometheus/Grafana Observability & Resilience Testing

> Archived approved Antigravity plan artifact (machine-local paths normalized to repository-relative paths).

## Goal Description

Expand **FocusShield** from a 1-source pipeline into a production-style, observable, fault-tolerant 5-source datahub:

1. **5 Heterogeneous Mock Sources (`services/generator/` & `libs/contracts/`)**: Expand from `ios-screentime-mock` to all 5 sources defined in `docs/SPEC.md` (`ios-screentime-mock`, `macos-window-mock`, `browser-ext-mock`, `chat-ping-mock`, `calendar-mock`) with `--source all` support. Showcase the **ETL-side normalization adapter** pattern on `chat-ping-mock` (raw `RawPingEvent` heartbeats landed in S3 → normalized to canonical `RawActivityEvent` intervals inside `etl-worker`), requiring **zero ClickHouse or PostgreSQL schema migrations**.
2. **Accurate DLQ Attribution & Live SQS Queue Depth Metrics (`services/etl-worker/`)**: Extract the real `source` label on DLQ failures (replacing `"unknown"`), add live SQS main queue and DLQ depth Prometheus gauges (`focus_shield_sqs_queue_messages`, `focus_shield_sqs_dlq_messages`), and support fast local SQS `VisibilityTimeout` (`5s` in LocalStack; `60s` in M4 AWS Terraform) for deterministic chaos testing.
3. **Prometheus & Auto-Provisioned Grafana Ops Stack (`infra/local/prometheus/`, `infra/local/grafana/`, `infra/local/docker-compose.yml`)**: Scrape `etl-worker:9101` and `api:8000`, define ops alert rules (`FocusShieldDlqNonEmpty`, `FocusShieldEtlBatchFailureSpike`, `FocusShieldApi5xxErrors`), and auto-provision a ready-to-demo **FocusShield DataHub Operations** Grafana dashboard at `http://localhost:3001` (strictly separated from the React product UI at `http://localhost:3000`).
4. **Executable Resilience & Chaos Verification (`scripts/verify_m3_resilience.sh`)**: Prove end-to-end 5-source fan-in, duplicate-batch zero double-counting (ClickHouse `FINAL` + Postgres `ON CONFLICT`), record-level poison-pill isolation, corrupt-gzip → SQS DLQ routing (`maxReceiveCount = 3`), and live Prometheus/Grafana metric ingestion.

```mermaid
flowchart LR
    subgraph Sources["5 Mock Sources (services/generator --source all)"]
        Src1["ios-screentime-mock (Intervals)"]
        Src2["macos-window-mock (Intervals)"]
        Src3["browser-ext-mock (Intervals)"]
        Src4["chat-ping-mock (Raw Pings)"]
        Src5["calendar-mock (Intervals)"]
    end

    Src1 -->|".jsonl.gz"| S3Bucket["S3: raw/source/dt=YYYY-MM-DD"]
    Src2 -->|".jsonl.gz"| S3Bucket
    Src3 -->|".jsonl.gz"| S3Bucket
    Src4 -->|".jsonl.gz"| S3Bucket
    Src5 -->|".jsonl.gz"| S3Bucket
    S3Bucket --> SQS["SQS Main Queue"]
    SQS -.->|"3 failures (corrupt gzip)"| DLQ["SQS DLQ"]
    SQS --> ETL["ETL Worker (Ping Adapter, Validate, Split)"]
    ETL --> CH[("ClickHouse FINAL")]
    ETL -.->|"/metrics :9101 (batches, records, dlq, sqs depth)"| Prom["Prometheus :9090 + Alert Rules"]
    API["FastAPI :8000"] -.->|"/metrics :8000"| Prom
    Prom --> Graf["Grafana Ops :3001 (Auto-Provisioned Dashboard)"]
```

---

## Key Architecture & Review Decisions

- **Grafana Port & Access**: Runs on `http://localhost:3001` (`admin` / `admin`, anonymous viewer enabled) to avoid colliding with React Web UI on `:3000`.
- **OCSF-Style Canonical Envelope + ETL Adapter**: `chat-ping-mock` uploads raw `RawPingEvent` records to S3 so `etl-worker` demonstrates real ETL-side normalization (`parse_raw_record_json()`) into `RawActivityEvent` with zero ClickHouse/Postgres migrations.
- **Fast Local SQS `VisibilityTimeout` (`5s`)**: Parameterized via `SQS_VISIBILITY_TIMEOUT` in `infra/local/localstack/init-aws.sh` so chaos DLQ verification completes in ~15 seconds locally while AWS Terraform keeps `60s`.
- **Lean Invalid-Record Isolation**: Record-level validation failures continue to emit structured logs + `focus_shield_etl_records_total{source, status="invalid"}` without an extra S3 quarantine bucket.

---

## Proposed Changes

1. **Shared Contracts (`libs/contracts/`)**: `RawPingEvent`, `normalize_ping_to_interval()`, `parse_raw_record_json()`, and unit tests.
2. **Multi-Source Generator (`services/generator/`)**: `sources.py` (`SOURCE_REGISTRY` for all 5 sources), updated `mock_data.py`, `--source all` in `cli.py`, and tests.
3. **ETL Worker (`services/etl-worker/`)**: Ping normalization in `processor.py`, exact DLQ `source` extraction and live SQS/DLQ gauges in `worker.py` / `metrics.py` / `config.py`, and tests.
4. **Observability & Stack (`infra/local/`)**: `prometheus/prometheus.yml`, `prometheus/alert_rules.yml`, `grafana/provisioning/*`, `grafana/dashboards/focus-shield-ops.json`, updated `docker-compose.yml` (9 services), `init-aws.sh`, `Makefile`, `.env.example`.
5. **UI Polish (`services/web-ui/`)**: Subtle `source` subtitle in `AppBreakdownTable.tsx`.
6. **Chaos Verification (`scripts/verify_m3_resilience.sh`)**: End-to-end 7-step multi-source, idempotency, poison-pill, DLQ, and Prometheus/Grafana verification.
