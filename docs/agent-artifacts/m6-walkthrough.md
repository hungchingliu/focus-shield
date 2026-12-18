# M6 Walkthrough — Flexible Multi-Day Ingestion, 30-Day Backfill & Range-Aware Rollups

> Archived verified Antigravity walkthrough artifact (machine-local paths normalized to repository-relative paths).

## What Was Built

Milestone 6 unlocked FocusShield's multi-day analytics (`7D`, `14D`, `30D`, and custom ranges) by making both data generation/ingestion and Airflow OLAP rollups date-range flexible, deterministic, and backfill-ready across local Docker Compose and AWS `k3s`:

1. **Multi-Day Realistic Generator (`services/generator/`)**
   - `mock_data.py`: Added `GeneratorProfile.REALISTIC` (`resolve_effective_profile` + `resolve_daily_count`) generating deterministic weekday (`NORMAL` + Wednesday `MIDNIGHT_CROSSOVER`) vs. weekend (`HEAVY_SNS` with `+15–35%` volume) curves.
   - `cli.py`: Added `--days N`, `--start-date`, and `--end-date` (validated up to 365 days), per-`(day, source)` deterministic PRNG seeds and S3 partition batch IDs, and structured `backfill_completed` summary logging.
   - `tests/test_generator.py`: Added unit tests for date range resolution, validation errors, realistic weekday/weekend determinism, and multi-day S3 key partitioning.

2. **Range- & Dirty-Date-Aware Airflow Rollups (`services/airflow/`)**
   - `sql.py` & `rollup.py`: Added `CLICKHOUSE_DISCOVER_DATES_SQL`, `discover_dirty_dates()`, `resolve_target_dates()` (supporting `metric_date`, `days`, `start_date`/`end_date`, `auto_discover` + `lookback_hours`, and default scheduled `ds`), `rollup_dates_to_postgres()` (reusing ClickHouse/Postgres connections with atomic per-date transactions to avoid `LocalExecutor` fork storms), and `verify_rollup_quality_for_dates()`.
   - `dags/daily_screentime_rollup.py`: Added typed Airflow UI `Param` fields for **Trigger DAG w/ config** and updated the 3-task graph to `resolve_target_dates -> rollup_dates_to_postgres -> verify_rollup_quality`.
   - `tests/test_rollup.py`: Added unit tests for all 5 date-resolution modes, validation errors, and multi-date rollup + reconciliation checks.

3. **Helm, Terraform, CI/CD & Executable E2E Gate**
   - `infra/helm/focus-shield/`: Added multi-day flags to `templates/generator-job.yaml`, defaulted AWS demo seeding to `30` days (`realistic`), and added opt-in `templates/generator-cronjob.yaml` (`enabled: false` by default, preserving producer/Airflow decoupling).
   - `infra/terraform/variables.tf`: Raised default `s3_lifecycle_expiration_days` from `7` to `30`.
   - `.github/workflows/deploy-aws.yml`: Added `seed_days` choice (`1`/`7`/`14`/`30`, default `30`), SQS drain polling via `etl-worker` (`boto3` + IMDSv2) before rollup, and Airflow `--conf '{"auto_discover": true, "lookback_hours": 24}'`.
   - `scripts/verify_m6_backfill.sh` & `Makefile` (`make seed-backfill`, `make verify-m6`): Automated 30-day realistic backfill, ClickHouse partition verification, Airflow `auto_discover` rollup, and cross-table API reconciliation check.

---

## Validation Results

| Verification Gate | Command | Result |
| :--- | :--- | :--- |
| Python Lint & Strict Types | `.venv/bin/ruff check . && .venv/bin/mypy libs services` | **PASS** (0 errors across all source files) |
| Python Unit Tests | `.venv/bin/pytest` | **PASS** (49 passed at M6 closeout; 58 passed with M7) |
| 30-Day CLI Dry-Run | `.venv/bin/focus-shield-generate --date 2026-12-16 --days 30 --count 25 --source all --profile realistic --dry-run` | **PASS** (`150` batches, `3,925` records across 30 UTC dates) |
| Terraform + Helm + CD IaC | `scripts/verify_m4_iac.sh` | **PASS** (`generatorJob` + `generatorCronJob` linted & rendered cleanly) |
| **Live 30-Day E2E Smoke** | **`scripts/verify_m6_backfill.sh`** (`make verify-m6`) | **PASS** (`812` rows across `30` distinct UTC dates & `5` sources → Airflow `auto_discover` rollup → `30` daily trend points totaling `1,184,969s` matched identically across device & category tables) |

### Live E2E Output (`scripts/verify_m6_backfill.sh`)
```text
[verify-m6] 1/5 Checking health of local FocusShield services...
[verify-m6] All required local services are healthy.
[verify-m6] 2/5 Generating 30-day realistic 5-source backfill (2026-11-19..2026-12-18)...
[verify-m6] 3/5 Waiting for ETL worker to ingest all 30 date partitions & 5 sources into ClickHouse...
[verify-m6] Verified ClickHouse ingested 812 rows across 30 dates and 5 sources.
[verify-m6] 4/5 Running Airflow daily_screentime_rollup with auto_discover=true...
[verify-m6] Airflow auto_discover rollup and quality reconciliation succeeded.
[verify-m6] 5/5 Verifying FastAPI 30-day trends & category breakdown consistency...
[verify-m6] Verified 30 daily trend points (1184969s total, matched across device & category tables).
[verify-m6] PASS: M6 30-day realistic backfill and Airflow auto_discover rollup verified!
```
