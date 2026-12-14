# M2 Walkthrough — OLAP Rollups, FastAPI Serving API & React Web UI

> Archived verified Antigravity walkthrough artifact (machine-local paths normalized to repository-relative paths).

## What Was Built

Milestone 2 completes the analytical serving and product UI layers of **FocusShield** on top of the M1 ingestion pipeline (`LocalStack S3/SQS → ETL Worker → ClickHouse`):

1. **Shared API Contracts (`libs/contracts/`)**
   - `libs/contracts/focus_shield/contracts/api.py`: Added Pydantic v2 response models (`DeviceItem`, `DailyTrendPoint`, `CategoryBreakdownItem`, `AppBreakdownItem`, `RawEventDrilldownItem`, `HealthResponse`, `ReadinessResponse`) and the standardized `ErrorEnvelope` while keeping `libs/contracts/` strictly dependency-light.

2. **PostgreSQL 16 Serving Store (`infra/local/postgres/`)**
   - `infra/local/postgres/01-create-airflow-db.sql`: Isolates Airflow metadata into a dedicated `airflow` database.
   - `infra/local/postgres/02-init-focus-shield.sql`: Exact DDLs from `docs/SPEC.md` Section 4.2 (`daily_device_summary`, `daily_category_summary`, `daily_app_summary`, and `idx_daily_app_summary_date_cat`).

3. **Apache Airflow Daily OLAP Pipeline (`services/airflow/`)**
   - `services/airflow/src/focus_shield_airflow/{sql,rollup}.py`: Deduplicated ClickHouse `FINAL` daily aggregations, single-transaction PostgreSQL `INSERT ... ON CONFLICT (...) DO UPDATE` upserts, and cross-table quality verification (`device == category == app` duration sums, zero negative rows).
   - `services/airflow/dags/daily_screentime_rollup.py`: Thin Airflow DAG (`15 0 * * *`, `extract_clickhouse_rollups >> upsert_postgres_summaries >> verify_rollup_quality`).
   - `services/airflow/Dockerfile` & `entrypoint.sh`: Single-container `apache/airflow:2.10.4-python3.11` (`LocalExecutor` on PostgreSQL, `:8080`).

4. **FastAPI Hybrid Serving API (`services/api/`)**
   - Layered **Router → Service → Repository** architecture:
     - `repositories/postgres.py`: Async SQLAlchemy 2.0 (`asyncpg`) queries for `/v1/devices`, `/v1/trends/daily` (including multi-device CTE aggregation), `/v1/breakdown/categories`, and `/v1/breakdown/apps`.
     - `repositories/clickhouse.py`: Partition-pruned `FINAL` ClickHouse queries for `/v1/drilldown/events` (run off-loop via `asyncio.to_thread` with thread-safe locking).
     - `app.py`, `service.py`, `errors.py`, `metrics.py`: Full **OpenAPI 3.1 + Swagger UI (`/docs`) + ReDoc (`/redoc`)** with tag groups, pre-filled query examples, `ErrorEnvelope` responses, `structlog` JSON logs, and Prometheus metrics (`focus_shield_api_requests_total`, `focus_shield_api_request_duration_seconds`).

5. **React Web UI (`services/web-ui/`)**
   - Vite + React 18 + TypeScript + Recharts + Tailwind CSS dashboard (`FilterBar`, `KpiCards`, interactive `DailyTrendChart`, interactive `CategoryBarChart`, `AppBreakdownTable`, `RawSessionDrawer` querying ClickHouse, and a header **Swagger UI** link).
   - Multi-stage `Dockerfile` + `nginx.conf` serving the app on `:3000` and reverse-proxying `/v1/*`, `/health`, `/ready`, `/docs`, `/redoc`, and `/openapi.json` to `focus-shield-api:8000`.

6. **Full Local Stack & M2 E2E Verification**
   - Updated `infra/local/docker-compose.yml` (7 services: `localstack`, `clickhouse`, `postgres`, `etl-worker`, `airflow`, `api`, `web-ui`), `Makefile`, `pyproject.toml`, and `.env.example`.
   - Added `scripts/verify_m2_olap_api.sh`.

---

## Live Dashboard Visual Verification

Verified live in browser at `http://localhost:3000` (and Swagger UI at `http://localhost:3000/docs`) with **0 console errors** and **HTTP 200** across all API/drill-down requests:

![FocusShield React Web UI Dashboard](./m2-dashboard.png)

---

## Validation Results

| Gate | Command | Result |
| :--- | :--- | :--- |
| Python Lint | `ruff check .` | **All checks passed!** (0 errors/warnings) |
| Strict Type Check | `mypy libs services` | **Success: no issues found in 39 source files** |
| Python Unit Tests | `pytest` | **34 passed in 0.65s** (`test_contracts`, `test_generator`, `test_etl_worker`, `test_rollup`, `test_api`) |
| React Lint & Build | `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` | **ESLint 0 errors; `tsc -b && vite build` succeeded** |
| M2 E2E Verification | `scripts/verify_m2_olap_api.sh` | **PASS** — 7 healthy containers; 3 UTC days seeded (`20` + `20` + `21` rows); Airflow `daily_screentime_rollup` succeeded across all 3 days; duplicate Airflow rerun proved PostgreSQL `ON CONFLICT` idempotency (`device=category=app=47593s` across 11 app rows); all FastAPI routes, `ErrorEnvelope` (`400 INVALID_DATE_RANGE`), Swagger UI, Prometheus metrics, and nginx proxy verified |
| M1 Regression Check | `scripts/verify_m1_poc.sh` | **PASS** — M1 ingestion, midnight UTC split, and `ReplacingMergeTree` deduplication verified with zero regression |
| Browser UI & Swagger | Live check at `http://localhost:3000` & `http://localhost:3000/docs` | **PASS** — KPI cards (`26h 57m`, `8h 59m`, `Productivity`, `VS Code`), Line Chart, Bar Chart, Daily App Table, ClickHouse Raw Session Drawer (`7 of 7 FINAL` events), and Swagger UI (`OAS 3.1`) all verified with 0 console errors |

### Sample PostgreSQL `daily_device_summary` Snapshot
```text
 metric_date |   device_id    | total_duration_sec | session_count | unique_apps_count | top_category  |  top_app
-------------+----------------+--------------------+---------------+-------------------+---------------+-----------
 2026-12-12  | iphone-15-pro  |              14376 |            10 |                 5 | Entertainment | YouTube
 2026-12-12  | macbook-pro-14 |              12125 |            10 |                 5 | Productivity  | VS Code
 2026-12-13  | iphone-15-pro  |               7359 |             8 |                 4 | Social        | Instagram
 2026-12-13  | macbook-pro-14 |              15586 |            12 |                 5 | Social        | YouTube
 2026-12-14  | iphone-15-pro  |              24011 |            19 |                 5 | Productivity  | VS Code
 2026-12-14  | macbook-pro-14 |              23582 |            21 |                 6 | Social        | VS Code
```

### Notable Fixes During Bring-Up
1. **ClickHouse JOIN Column Aliases**: Selecting `b.device_id` without an explicit `AS device_id` caused ClickHouse to return qualified column names (`b.device_id`), triggering `KeyError: 'device_id'` during PostgreSQL upsert. Adding explicit `AS <column>` aliases resolved it cleanly.
2. **Airflow Root Logger Preservation**: Replaced `logging.basicConfig(..., force=True)` in `focus_shield_airflow.logging` with a dedicated named logger (`logging.getLogger(service_name)`) so Airflow retains full task log output and stack traces.
