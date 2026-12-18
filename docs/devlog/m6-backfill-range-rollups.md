# M6 — Flexible Multi-Day Ingestion, 30-Day Backfill & Range-Aware Rollups

- **Date**: 2026-12-16
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m6-plan.md`, `docs/agent-artifacts/m6-walkthrough.md`

## Goal
Enable full multi-day analytics (`7D`, `14D`, `30D`, and custom ranges) in FocusShield by supporting deterministic multi-day S3 backfills (with realistic weekday/weekend traffic variance), range- and dirty-date-aware Airflow rollups, opt-in Kubernetes `CronJob` ingestion, and SQS drain-synchronized CI/CD seeding.

## What Was Built
- **Multi-Day Generator Backfill & Realistic Traffic Profile**:
  - `services/generator/src/focus_shield_generator/mock_data.py`: Added `GeneratorProfile.REALISTIC` with deterministic `resolve_effective_profile` (weekdays `NORMAL`, Wednesday `MIDNIGHT_CROSSOVER`, weekends `HEAVY_SNS`) and `resolve_daily_count` (deterministic weekday/weekend volume variance).
  - `services/generator/src/focus_shield_generator/cli.py`: Added `--days`, `--start-date`, `--end-date` (max 365 days), deterministic per-`(day, source)` PRNG seeds and S3 partition batch IDs, and `backfill_completed` summary structured logging.
  - `services/generator/tests/test_generator.py`: Added unit tests for date range resolution, validation errors, realistic weekday/weekend determinism, and multi-day S3 key partitioning.
- **Range- & Auto-Discover-Aware Airflow Rollup Pipeline**:
  - `services/airflow/src/focus_shield_airflow/sql.py`: Added `CLICKHOUSE_DISCOVER_DATES_SQL` to find recently ingested `event_date` partitions within `lookback_hours`.
  - `services/airflow/src/focus_shield_airflow/rollup.py`: Added `discover_dirty_dates`, `resolve_target_dates` (supporting `metric_date`, `days`, `start_date`/`end_date`, `auto_discover`, and default scheduled `ds`), `rollup_dates_to_postgres` (reused DB clients with atomic per-date PostgreSQL commits), and `verify_rollup_quality_for_dates`.
  - `services/airflow/dags/daily_screentime_rollup.py`: Added typed Airflow `Param` definitions for interactive UI triggers (`Trigger DAG w/ config`) and updated the 3-task graph to `resolve_target_dates -> rollup_dates_to_postgres -> verify_rollup_quality`.
  - `services/airflow/tests/test_rollup.py`: Added unit tests covering all 5 `resolve_target_dates` modes, validation errors, and multi-date rollup + reconciliation checks.
- **Helm, Terraform, GitHub Actions CD & Ops Docs**:
  - `infra/helm/focus-shield/templates/generator-job.yaml`, `values.yaml`, `values-aws-demo.yaml`: Wired `--days`, `--start-date`, `--end-date`, and defaulted AWS demo seeding to `30` days (`realistic` profile).
  - `infra/helm/focus-shield/templates/generator-cronjob.yaml`: Added opt-in Kubernetes `CronJob` (`generatorCronJob.enabled: false` by default) to keep mock data producers cleanly decoupled from Airflow.
  - `infra/terraform/variables.tf`: Increased default `s3_lifecycle_expiration_days` from `7` to `30` to match the 30-day backfill window.
  - `.github/workflows/deploy-aws.yml`: Added `seed_days` choice (`1`, `7`, `14`, `30`, default `30`), SQS queue drain wait loop via `etl-worker`'s `boto3` + IAM Instance Profile before rollup, and Airflow `--conf '{"auto_discover": true, "lookback_hours": 24}'`.
  - `Makefile` (`make seed-backfill`), `docs/RUNBOOK.md`, and `scripts/verify_m4_iac.sh`.

## Key Decisions & Trade-offs
- **Kubernetes `Job`/`CronJob` vs. Airflow DAG for Data Generation**: Kept the generator strictly as a decoupled Kubernetes `Job` (one-shot backfill) and opt-in `CronJob` (ongoing simulation), reserving Airflow for OLAP rollups and reconciliation (and future pull-based SaaS extractors like Google Calendar). This preserves the production producer/consumer boundary (`Producers -> S3 -> SQS -> ETL -> ClickHouse -> Airflow -> PostgreSQL`).
- **In-Task Date Loop vs. Dynamic Task Mapping on `LocalExecutor`**: Iterating dates inside `rollup_dates_to_postgres` with atomic per-date PostgreSQL transactions avoids spawning 90 Airflow worker subprocesses for a 30-day backfill on a single-node `m7i-flex.large` (`2 vCPU` / `2.5Gi` Airflow pod limit), completing 30 days in ~2 seconds with minimal XCom overhead.
- **SQS Drain Polling via `etl-worker` Pod**: Because the `k3s` EC2 host does not pre-install the AWS CLI, polling `ApproximateNumberOfMessages` + `ApproximateNumberOfMessagesNotVisible` inside `deployment/focus-shield-etl-worker` reuses `boto3` and IMDSv2 IAM credentials with zero extra host dependencies.

## Verification Evidence
- `.venv/bin/ruff check . && .venv/bin/mypy libs services` → `All checks passed!` / `Success: no issues found in 40 source files`
- `.venv/bin/pytest` → `49 passed in 0.70s`
- `.venv/bin/focus-shield-generate --date 2026-12-16 --days 30 --count 25 --source all --profile realistic --dry-run` → `150` batches (`3,925` records across `2026-11-17`..`2026-12-16`)
- `deploy-aws.yml` YAML + `/bin/sh -n` + inline Python AST check → `PASS`
- `scripts/verify_m4_iac.sh` → `PASS` (Terraform root + bootstrap valid, Grafana/Prometheus 0 diff, Helm lint 0 failed with `generatorJob` + `generatorCronJob`, 26 rendered Kubernetes manifests valid, CI/CD workflows valid)

## Lessons Learned / Next Slice
- When embedding multi-line inline Python inside a GitHub Actions `run: |` heredoc, match the literal block's base indentation so YAML strips it cleanly to column 0 for Python.
- **Next Slice (M7)**: Hot + Cold streaming path (Redis Streams or Redpanda + real-time distraction alert engine + SSE live UI banner) or **M8** (first real macOS window & calendar collectors).
