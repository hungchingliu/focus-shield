# M3 Walkthrough — Multi-Source Expansion (5 Sources), Prometheus/Grafana Observability & Resilience Testing

> Archived verified Antigravity walkthrough artifact (machine-local paths normalized to repository-relative paths).

## What Was Built

Milestone 3 expands **FocusShield** into a 5-source, observable, fault-tolerant datahub with zero ClickHouse or PostgreSQL schema migrations:

1. **ETL-Side Ping Normalization Contract (`libs/contracts/`)**
   - `libs/contracts/focus_shield/contracts/events.py`: Added `RawPingEvent`, `normalize_ping_to_interval()`, and `parse_raw_record_json()` so `etl-worker` seamlessly ingests both canonical intervals and raw heartbeat pings (`observed_at`, `heartbeat_sec`) into the same `RawActivityEvent` schema before midnight UTC splitting.

2. **5 Heterogeneous Mock Sources (`services/generator/`)**
   - `services/generator/src/focus_shield_generator/{sources,mock_data,cli}.py`: Added a pluggable `SOURCE_REGISTRY` covering all 5 sources (`ios-screentime-mock`, `macos-window-mock`, `browser-ext-mock`, `chat-ping-mock`, `calendar-mock`) with `--source all` fan-out. `chat-ping-mock` lands raw `RawPingEvent` records in S3 to exercise live ETL-side OCSF-style normalization.

3. **ETL Worker Resilience & Queue Depth Telemetry (`services/etl-worker/`)**
   - `services/etl-worker/src/focus_shield_etl/{processor,worker,metrics,config}.py`:
     - Normalized raw pings via `parse_raw_record_json()`.
     - Extracted exact `source` labels from SQS S3 notification bodies for `focus_shield_etl_dlq_total{reason, source}`.
     - Added live SQS queue & DLQ depth Prometheus gauges (`focus_shield_sqs_queue_messages`, `focus_shield_sqs_dlq_messages`).
   - `infra/local/localstack/init-aws.sh`: Parameterized local `SQS_VISIBILITY_TIMEOUT` (default `5s` locally for fast DLQ chaos testing; `60s` in M4 AWS Terraform).

4. **Prometheus & Auto-Provisioned Grafana Ops Stack (`infra/local/`)**
   - `infra/local/prometheus/{prometheus.yml,alert_rules.yml}`: Scrapes `etl-worker:9101` and `api:8000` every 5s with 3 alert rules (`FocusShieldDlqNonEmpty`, `FocusShieldEtlBatchFailureSpike`, `FocusShieldApi5xxErrors`).
   - `infra/local/grafana/provisioning/*` & `infra/local/grafana/dashboards/focus-shield-ops.json`: Auto-provisioned **FocusShield DataHub Operations** dashboard at `http://localhost:3001` (strictly separate from React Web UI at `http://localhost:3000`).
   - Updated `infra/local/docker-compose.yml` (9 services), `Makefile`, `.env.example`, and `services/web-ui/src/components/AppBreakdownTable.tsx`.

5. **Executable M3 Chaos & Resilience Verification**
   - `scripts/verify_m3_resilience.sh`: Verifies all 9 services, 5-source fan-in + ping normalization, duplicate-batch zero double-counting, record-level poison-pill isolation, corrupt-gzip → SQS DLQ redrive + recovery, live Prometheus PromQL queries, and Grafana provisioning.

---

## Live Grafana Operations Dashboard Verification

Verified live in browser at `http://localhost:3001/d/focus-shield-ops` with all 5 sources, p95 latency, invalid records, and live SQS DLQ depth rendering from Prometheus:

![FocusShield DataHub Operations Grafana Dashboard](./m3-grafana-ops.png)

---

## Validation Results

| Gate | Command | Result |
| :--- | :--- | :--- |
| Python Lint | `ruff check .` | **All checks passed!** (0 errors/warnings) |
| Strict Type Check | `mypy libs services` | **Success: no issues found in 40 source files** |
| Python Unit Tests | `pytest` | **40 passed in 0.58s** (including `RawPingEvent`, 5-source generator, ping ETL adapter, DLQ source extraction & SQS depth gauges) |
| React Lint & Build | `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` | **ESLint 0 errors; `tsc -b && vite build` succeeded** |
| M3 Resilience & Chaos E2E | `scripts/verify_m3_resilience.sh` | **PASS (34s)** — 9 healthy services; 75 rows across all 5 sources (15 ETL-normalized `chat-ping-mock` intervals); duplicate batch = 0 double-counting in ClickHouse & PostgreSQL; poison-pill isolated (`10` valid + `+2` invalid metric); corrupt gzip routed to `focus-shield-ingest-dlq` after 3 retries (`BadGzipFile` metric + live DLQ gauge) with healthy post-DLQ ingestion; Prometheus targets UP & PromQL verified; Grafana datasource + Ops dashboard provisioned |
| M1 & M2 Regression Suites | `scripts/verify_m1_poc.sh && scripts/verify_m2_olap_api.sh` | **PASS** — Zero regressions across M1 ingestion/midnight-split and M2 Airflow/PostgreSQL/FastAPI/React serving |
| Live Browser Check | `http://localhost:3000` & `http://localhost:3001/d/focus-shield-ops` | **PASS** — React UI rendered 28 multi-source apps on `2026-12-15` (0 console errors); Grafana displayed live KPIs (`20` batches, `306` records, `4` invalid, `2` DLQ depth, `179` API requests, `0` 5xx) and 5-source time-series panels |

### Sample ClickHouse 5-Source Breakdown (`2026-12-15`)
```text
   ┌─source──────────────┬─events─┬─total_sec─┐
1. │ calendar-mock       │     18 │     51268 │
2. │ ios-screentime-mock │     25 │     30030 │
3. │ macos-window-mock   │     15 │     19848 │
4. │ browser-ext-mock    │     15 │     16332 │
5. │ chat-ping-mock      │     15 │      2684 │
   └─────────────────────┴────────┴───────────┘
```

### Notable Fix During M3 Verification
- `prometheus_client` sorts exposition label keys alphabetically (`{reason="BadGzipFile",source="ios-screentime-mock"}`); updated the `awk` matcher in `scripts/verify_m3_resilience.sh` accordingly.
