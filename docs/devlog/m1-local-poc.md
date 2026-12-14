# M1 — Local Screen Time E2E POC (S3 → SQS → ETL Worker → ClickHouse)

- **Date**: 2026-12-14
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m1-plan.md`, `docs/agent-artifacts/m1-walkthrough.md`

## Goal
Prove the core event-driven ingestion loop locally with one Screen Time mock source (`ios-screentime-mock`), shared Pydantic v2 contracts, UTC midnight interval splitting, idempotent ClickHouse writes, structured JSON logs, and Prometheus metrics.

## What Was Built
- **Workspace Harness**: `.python-version` (`3.11`), root `pyproject.toml` (`uv` workspace + `ruff` + strict `mypy` + `pytest`), and `.env.example`.
- **Shared Contracts (`libs/contracts/`)**: `ActivityCategory`, `RawActivityEvent` (UTC normalization + duration checks), deterministic `split_event_at_utc_midnight()` (`uuid5` child IDs), and `parse_s3_event_notification()` (URL decoding + `s3:TestEvent` handling).
- **Local Infrastructure (`infra/local/`)**: `docker-compose.yml` running LocalStack (`s3,sqs`), ClickHouse `24.8-alpine`, and `focus-shield-etl-worker`; `localstack/init-aws.sh` wiring S3 `focus-shield-raw-logs` → SQS `focus-shield-ingest-queue` + DLQ (`maxReceiveCount=3`); `clickhouse/init.sql` creating `focus_shield.raw_activity_events` (`ReplacingMergeTree`).
- **Mock Generator (`services/generator/`)**: Seeded CLI (`focus-shield-generate`) supporting `normal`, `heavy_sns`, `midnight_crossover`, `poison_pill`, and `--corrupt-gzip`, streaming gzipped JSONL directly to S3 in memory.
- **ETL Worker (`services/etl-worker/`)**: SQS long-poller, `BatchProcessor`, `ClickHouseSink`, `structlog` JSON logs, Prometheus `/metrics` on `:9101`, and `Dockerfile`.
- **E2E Verification (`scripts/verify_m1_poc.sh`)**: Automated smoke test asserting ingestion, UTC midnight split, `ReplacingMergeTree` deduplication, and Prometheus metrics.

## Key Decisions & Trade-offs
- **Pinned Python 3.11** (`.python-version`) to match `python:3.11-slim` Docker images and avoid Python 3.14 wheel issues.
- **Kept M1 invalid-record handling lean** (structured warning log + `focus_shield_etl_records_total{status="invalid"}` metric); optional S3 Quarantine bucket (`quarantine/<source>/...`) deferred cleanly to M3 resilience work.
- **Healthcheck-gated startup**: LocalStack healthcheck verifies the actual SQS queue and S3 bucket exist before `etl-worker` starts.

## Verification Evidence
- `.venv/bin/ruff check .` → `All checks passed!`
- `.venv/bin/mypy libs services` → `Success: no issues found in 19 source files`
- `.venv/bin/pytest` → `18 passed in 0.19s`
- `docker compose -f infra/local/docker-compose.yml up -d --build && scripts/verify_m1_poc.sh` → `PASS`:
  - 20 `midnight_crossover` events → 21 ClickHouse rows (20 on `2026-12-14` + 1 spillover on `2026-12-15`).
  - Identical re-upload processed (`batches: 0 -> 2`) while `FINAL` deduplicated count stayed 21.
  - Prometheus `/metrics` and `focus-shield-etl-worker` structured JSON logs verified.

## Lessons Learned / Next Slice
- **LocalStack AWS CLI gotcha**: `awslocal sqs create-queue --attributes` requires a JSON object (not `Key=Val` shorthand) when passing `RedrivePolicy` with embedded JSON quotes. (Good candidate for `/learn`!)
- **Next Slice (M2)**: Add PostgreSQL + Apache Airflow (`daily_screentime_rollup` DAG with `ON CONFLICT DO UPDATE`), FastAPI serving layer (`services/api/`), and initial React Web UI (`services/web-ui/`) with daily trend line chart, category bar chart, and clickable drill-down table.
