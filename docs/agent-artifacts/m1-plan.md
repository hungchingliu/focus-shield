# M1 Implementation Plan — Minimal E2E POC (Archived)

- **Milestone**: M1 — Local Screen Time E2E POC (1 Source)
- **Date**: 2026-12-14
- **Approval**: Approved by user

## Goal
Build and verify the local Screen Time ingestion pipeline (`ios-screentime-mock` → LocalStack S3 `focus-shield-raw-logs` → SQS `focus-shield-ingest-queue` + DLQ → `focus-shield-etl-worker` → ClickHouse `focus_shield.raw_activity_events`) with shared Pydantic v2 contracts, UTC midnight interval splitting, idempotency, structured JSON logs, Prometheus metrics, and an executable E2E smoke test.

## Planned Components
1. **Workspace Config**: `.python-version` (`3.11`), root `pyproject.toml` (`uv` workspace), `.env.example`.
2. **Shared Contracts (`libs/contracts/`)**: `ActivityCategory`, `RawActivityEvent`, `split_event_at_utc_midnight` (`uuid5` deterministic child IDs), `S3ObjectRef`, `parse_s3_event_notification`, and unit tests.
3. **Local Infrastructure (`infra/local/`)**: `docker-compose.yml` (LocalStack + ClickHouse + `etl-worker`), `localstack/init-aws.sh`, and `clickhouse/init.sql`.
4. **Mock Generator (`services/generator/`)**: Seeded CLI (`focus-shield-generate`) supporting `normal`, `heavy_sns`, `midnight_crossover`, `poison_pill`, and `--corrupt-gzip` with in-memory gzip S3 upload and unit tests.
5. **ETL Worker (`services/etl-worker/`)**: SQS long-poller, `BatchProcessor`, `ClickHouseSink`, `structlog` JSON logging, Prometheus metrics (`:9101`), `Dockerfile`, and unit tests.
6. **E2E Verification (`scripts/verify_m1_poc.sh`)**: Automated smoke test asserting ingestion, UTC midnight split, `ReplacingMergeTree` deduplication on duplicate batch upload, and Prometheus metrics.
