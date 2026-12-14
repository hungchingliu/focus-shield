# M1 Walkthrough — Local Screen Time E2E POC (Archived)

- **Milestone**: M1 — Local Screen Time E2E POC
- **Date**: 2026-12-14

## Summary of Changes
- Configured `uv` workspace pinned to Python 3.11 (`.python-version`, `pyproject.toml`, `.env.example`).
- Implemented dependency-light `libs/contracts/` (`RawActivityEvent`, `split_event_at_utc_midnight`, `parse_s3_event_notification`) + unit tests.
- Built `infra/local/` Docker Compose stack (LocalStack S3/SQS/DLQ init script, ClickHouse `ReplacingMergeTree` DDL, containerized `focus-shield-etl-worker`).
- Built `services/generator/` deterministic Screen Time mock CLI (`focus-shield-generate`) + unit tests.
- Built `services/etl-worker/` SQS long-poller, batch ClickHouse writer, structured JSON logging, Prometheus `/metrics`, `Dockerfile`, + unit tests.
- Built `scripts/verify_m1_poc.sh` automated E2E smoke verification script.

## Verification Evidence
- `ruff check .` → Passed (0 errors)
- `mypy libs services` (strict) → Passed (`no issues found in 19 source files`)
- `pytest` → 18 passed in 0.19s
- `docker compose -f infra/local/docker-compose.yml up -d --build && scripts/verify_m1_poc.sh` → PASS:
  - 20 generated `midnight_crossover` events ingested as 21 ClickHouse rows (20 on `2026-12-14`, 1 spillover on `2026-12-15`).
  - Re-uploading identical batch incremented processed batches (`0 -> 2`) while `FINAL` deduplicated ClickHouse count stayed 21.
  - Prometheus `/metrics` exposed `focus_shield_etl_batches_total` and `focus_shield_etl_records_total`.
  - `docker logs focus-shield-etl-worker` verified compliant JSON logs (`s3_test_event_ignored`, `batch_ingested` in 10.5–14.5 ms).
