# Milestone M6 Plan — Flexible Multi-Day Ingestion, 30-Day Backfill & Range-Aware Rollups

## Goal
Unlock full multi-day analytics (`7D`, `14D`, `30D`, and custom date ranges) in the FocusShield React Web UI and REST API by making both **data generation/ingestion** and **Airflow OLAP rollups** date-range flexible, deterministic, and backfill-ready — both locally and in the AWS `k3s` GitHub Actions deployment pipeline.

---

## Scope & Proposed Changes

### 1. Generator Service (`services/generator/`)
- **`services/generator/src/focus_shield_generator/mock_data.py`**:
  - Add `GeneratorProfile.REALISTIC = "realistic"` to `GeneratorProfile`.
  - Add deterministic weekday/weekend traffic regime resolution (`resolve_effective_profile`, `resolve_daily_count`) so `--profile realistic` produces believable 30-day trend curves while remaining **100% deterministic**:
    - **Weekdays (Mon–Fri)**: normal productivity/coding mix (`NORMAL`), slight daily volume variance (`±20%`), mid-week UTC midnight crossover (`MIDNIGHT_CROSSOVER` on Wednesdays) to exercise ETL day-splitting.
    - **Weekends (Sat–Sun)**: heavier social/entertainment mix (`HEAVY_SNS`) with `+15%` to `+35%` session volume.
- **`services/generator/src/focus_shield_generator/cli.py`**:
  - Keep `--date` (single UTC date, default today) fully backward-compatible.
  - Add flexible backfill flags:
    - `--days N` (`int >= 1`, default `1`): generates `N` consecutive UTC days ending on `--date` (e.g., `--days 30` covers `[today - 29d .. today]`).
    - `--start-date YYYY-MM-DD` and `--end-date YYYY-MM-DD`: explicit inclusive range.
  - Enforce clean validation (`start_date <= end_date`, mutually exclusive with `--days > 1`, max `365` days per invocation).
  - Derive deterministic per-`(day_index, source_index)` PRNG seed (`seed + day_idx * 100_000 + src_idx * 1000`) and distinct batch ID (`<base>-<YYYYMMDD>-<source>`) so re-running the same backfill generates identical `event_id`s (preserving `ReplacingMergeTree` zero-double-counting idempotency).
  - Log a concise summary at the end (`backfill_completed` with `days`, `sources`, `batches_processed`, `total_records`).

### 2. Airflow Rollup Pipeline (`services/airflow/`)
- **`services/airflow/src/focus_shield_airflow/sql.py`**:
  - Add `CLICKHOUSE_DISCOVER_DATES_SQL`:
    ```sql
    SELECT DISTINCT toString(event_date) AS metric_date
    FROM focus_shield.raw_activity_events
    WHERE ingested_at >= now64(3) - INTERVAL %(lookback_hours)s HOUR
    ORDER BY metric_date ASC
    ```
- **`services/airflow/src/focus_shield_airflow/rollup.py`**:
  - Add `discover_dirty_dates(ch_client, lookback_hours=24, logger=...) -> list[str]`.
  - Add `resolve_target_dates(conf, default_ds, ch_client, logger=...) -> list[str]` supporting **5 modes** cleanly (100% backward compatible):
    1. `{"metric_date": "YYYY-MM-DD"}` → single date
    2. `{"start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD"}` → inclusive range (max 365 days)
    3. `{"days": 30}` (optional `"end_date"`, defaults to `ds`) → N-day window ending on `end_date`/`ds`
    4. `{"auto_discover": true, "lookback_hours": 24}` → all `event_date` partitions in ClickHouse touched within `lookback_hours` (falls back to `[ds]` if empty)
    5. Empty conf (scheduled `15 0 * * *` run) → `[ds]`
  - Add `rollup_dates_to_postgres(dates, ch_client, pg_conn, logger=...) -> dict[str, dict[str, int]]` that processes each date in its own atomic PostgreSQL transaction while reusing one ClickHouse client and one PostgreSQL connection (avoids spawning 90 Airflow worker subprocesses on `LocalExecutor` / `m7i-flex.large`).
  - Add `verify_rollup_quality_for_dates(dates, pg_conn, logger=...) -> dict[str, dict[str, int]]` to verify cross-table reconciliation (`device_total == category_total == app_total`, zero negative values) across every rolled-up date.
- **`services/airflow/dags/daily_screentime_rollup.py`**:
  - Define typed Airflow `params` (`metric_date`, `days`, `start_date`, `end_date`, `auto_discover`, `lookback_hours`) so **Trigger DAG w/ config** in the Airflow UI renders an interactive form.
  - Keep a clean 3-task DAG graph:
    `resolve_target_dates` → `rollup_dates_to_postgres` → `verify_rollup_quality`

### 3. Helm Chart, Terraform & GitHub Actions CD
- **`infra/helm/focus-shield/values.yaml` & `values-aws-demo.yaml`**:
  - Extend `generatorJob` with `days: 1` (default in `values.yaml`; `30` in `values-aws-demo.yaml`), `startDate: ""`, `endDate: ""`, and `profile: realistic` for AWS demo.
  - Add optional `generatorCronJob` (`enabled: false` by default, `schedule: "0 */6 * * *"`, `source: all`, `count: 15`, `profile: realistic`) via new `infra/helm/focus-shield/templates/generator-cronjob.yaml` for hands-off continuous data flow.
- **`infra/helm/focus-shield/templates/generator-job.yaml`**:
  - Forward `--days`, `--start-date`, `--end-date` flags when configured.
- **`infra/terraform/variables.tf`**:
  - Bump default `s3_lifecycle_expiration_days` from `7` → `30` so raw S3 archives cover the full 30-day backfill window.
- **`.github/workflows/deploy-aws.yml`**:
  - Add `seed_days` `workflow_dispatch` choice input (`"1"`, `"7"`, `"14"`, `"30"`, default `"30"`).
  - Pass `--set generatorJob.days="${SEED_DAYS}" --set generatorJob.profile="realistic"` during Helm seed.
  - Replace the fixed `sleep 20` with a bounded **SQS queue drain wait loop** (polls `ApproximateNumberOfMessages` + `ApproximateNumberOfMessagesNotVisible` until `0` on two consecutive checks, up to 180s) so all 150 batches (`30 days × 5 sources`) are confirmed ingested into ClickHouse before triggering Airflow.
  - Trigger Airflow with `--conf '{"auto_discover": true, "lookback_hours": 24}'` so all newly ingested days roll up into PostgreSQL automatically.

### 4. Local Ergonomics & Documentation
- **`Makefile`**:
  - Add `make seed-backfill` (default `SEED_DAYS=30`) to run a 30-day backfill against the local Docker Compose stack and trigger the Airflow `auto_discover` rollup.
- **`docs/RUNBOOK.md`**:
  - Document 30-day backfill commands (local + AWS GitHub Actions + Airflow UI Trigger w/ config), optional `generatorCronJob`, and single-node capacity guardrails.
