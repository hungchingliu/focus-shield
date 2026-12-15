# M3 — Multi-Source Expansion (5 Sources), Prometheus/Grafana Ops & Resilience Testing

- **Date**: 2026-12-15
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m3-plan.md`, `docs/agent-artifacts/m3-walkthrough.md`, `docs/agent-artifacts/m3-grafana-ops.png`

## Goal
Scale FocusShield from 1 to 5 heterogeneous mock data sources with zero ClickHouse/PostgreSQL schema migrations, add full Prometheus + auto-provisioned Grafana engineering observability, and prove end-to-end resilience (duplicate-batch idempotency, poison-pill isolation, and SQS DLQ routing).

## What Was Built
- **Shared Ping Normalization Contract (`libs/contracts/`)**: Added `RawPingEvent`, `normalize_ping_to_interval()`, and `parse_raw_record_json()` in `events.py` while keeping `libs/contracts/` dependency-light.
- **5-Source Mock Generator (`services/generator/`)**: Created `sources.py` (`SOURCE_REGISTRY` for `ios-screentime-mock`, `macos-window-mock`, `browser-ext-mock`, `chat-ping-mock`, `calendar-mock`), updated `mock_data.py` so `chat-ping-mock` emits raw `RawPingEvent` records, and added `--source all` to `focus-shield-generate`.
- **ETL Worker Resilience & SQS Telemetry (`services/etl-worker/`)**: Wired `parse_raw_record_json()` into `BatchProcessor`, extracted real `source` labels from SQS S3 notification bodies for `focus_shield_etl_dlq_total{reason, source}`, and added live `focus_shield_sqs_queue_messages` & `focus_shield_sqs_dlq_messages` gauges.
- **Prometheus & Grafana Ops Observability (`infra/local/`)**: Added `prometheus/prometheus.yml`, `prometheus/alert_rules.yml` (`FocusShieldDlqNonEmpty`, `FocusShieldEtlBatchFailureSpike`, `FocusShieldApi5xxErrors`), auto-provisioned Grafana datasource & `focus-shield-ops.json` dashboard on `:3001`, parameterized local `SQS_VISIBILITY_TIMEOUT` (`5s`) in `init-aws.sh`, and expanded `docker-compose.yml` to 9 services.
- **React UI Polish (`services/web-ui/`)**: Added subtle `source` subtitle in `AppBreakdownTable.tsx`.
- **Chaos Verification (`scripts/verify_m3_resilience.sh`)**: Executable 7-step suite proving 5-source fan-in + ping normalization, duplicate-batch zero double-counting, record-level poison-pill isolation, corrupt-gzip → SQS DLQ redrive + recovery, and live Prometheus/Grafana telemetry.

## Key Decisions & Trade-offs
- **OCSF-style canonical envelope + 1 ETL-side adapter**: `chat-ping-mock` lands raw heartbeat pings in S3 (`raw/chat-ping-mock/...`) that `etl-worker` normalizes on ingest, demonstrating both producer-side canonical intervals and ETL-side adapter normalization with zero storage migrations.
- **Dedicated Grafana Ops port (`:3001`)**: Preserves strict separation between React product analytics (`:3000`) and Grafana engineering observability (`:3001`).
- **Live SQS depth gauges directly from `etl-worker`**: Avoids running an extra CloudWatch/SQS exporter container while giving Grafana live `main` vs `dlq` queue depth and alerting.

## Verification Evidence
- `.venv/bin/ruff check .` → `All checks passed!`
- `.venv/bin/mypy libs services` → `Success: no issues found in 40 source files`
- `.venv/bin/pytest` → `40 passed in 0.58s`
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → ESLint 0 errors; Vite production build succeeded
- `scripts/verify_m3_resilience.sh` → `PASS (34s)`:
  - 75 rows ingested across all 5 sources (including 15 ETL-normalized `chat-ping-mock` intervals).
  - Duplicate `macos-window-mock` batch + duplicate Airflow rollup produced zero double-counting (`15` rows / `19848s` in ClickHouse; `108157s` across 5 sources in PostgreSQL).
  - `poison_pill` batch ingested 10 valid rows and incremented `focus_shield_etl_records_total{status="invalid"}` by `+2`.
  - `--corrupt-gzip` routed to `focus-shield-ingest-dlq` after 3 retries (`focus_shield_etl_dlq_total{reason="BadGzipFile",source="ios-screentime-mock"}` + live `focus_shield_sqs_dlq_messages` gauge), followed by healthy post-DLQ ingestion.
  - Prometheus targets UP, live PromQL series confirmed, and Grafana Ops dashboard verified in browser (`http://localhost:3001/d/focus-shield-ops`).
- `scripts/verify_m1_poc.sh && scripts/verify_m2_olap_api.sh` → `PASS` (zero regressions).

## Lessons Learned / Next Slice
- **`prometheus_client` label ordering**: Prometheus exposition sorts metric labels alphabetically (`{reason="BadGzipFile",source="ios-screentime-mock"}`), regardless of the tuple order passed to `Counter(labelnames=...)`. Always match label keys independently or in alphabetical order in shell scripts.
- **Next Slice (M4)**: AWS `us-east-1` Terraform (`S3` with 7-day lifecycle, `SQS` + `DLQ` with 60s visibility timeout, IAM OIDC, single EC2 Graviton `k3s` host, \$5 AWS Budget alert), Helm charts (`infra/helm/`), GitHub Actions CI/CD, and `docs/RUNBOOK.md` (`make aws-up` / `make aws-down`).
