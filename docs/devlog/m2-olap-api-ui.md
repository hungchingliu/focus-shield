# M2 — OLAP Rollups (Airflow + PostgreSQL), FastAPI Serving API & React Web UI

- **Date**: 2026-12-14
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m2-plan.md`, `docs/agent-artifacts/m2-walkthrough.md`, `docs/agent-artifacts/m2-dashboard.png`

## Goal
Build the analytical serving and product UI layers end-to-end: scheduled daily ClickHouse → PostgreSQL OLAP rollups via Apache Airflow, a hybrid FastAPI REST API with OpenAPI 3.1 / Swagger UI documentation, and a React Screen Time dashboard with interactive charts and raw ClickHouse session drill-down.

## What Was Built
- **Shared API Contracts (`libs/contracts/`)**: Added `api.py` defining Pydantic v2 response models (`DeviceListResponse`, `DailyTrendsResponse`, `CategoryBreakdownResponse`, `AppBreakdownResponse`, `RawEventDrilldownResponse`, `HealthResponse`, `ReadinessResponse`) and the standardized `ErrorEnvelope`, keeping `libs/contracts/` dependency-light.
- **PostgreSQL 16 Serving Store (`infra/local/postgres/`)**: Added `01-create-airflow-db.sql` (isolated `airflow` metadata DB) and `02-init-focus-shield.sql` (`daily_device_summary`, `daily_category_summary`, `daily_app_summary`, and `idx_daily_app_summary_date_cat` matching `docs/SPEC.md` Section 4.2).
- **Apache Airflow Rollup Service (`services/airflow/`)**: Implemented `focus_shield_airflow` (`sql.py`, `rollup.py`, `config.py`, `logging.py`) and thin DAG `dags/daily_screentime_rollup.py` (`extract_clickhouse_rollups` using `FINAL` → single-transaction `upsert_postgres_summaries` using `ON CONFLICT DO UPDATE` → `verify_rollup_quality` asserting cross-table duration equality and non-negative totals), packaged in a single-container `LocalExecutor` `Dockerfile`.
- **FastAPI Hybrid Serving API (`services/api/`)**: Built layered Router → Service → Repository (`asyncpg` + SQLAlchemy 2.0 for PostgreSQL summaries; thread-safe `clickhouse-connect` via `asyncio.to_thread` for partition-pruned `FINAL` drill-down), OpenAPI 3.1 / Swagger UI (`/docs`, `/redoc`, `/openapi.json`) with pre-filled examples and documented error responses, `structlog` JSON logs, and Prometheus metrics (`focus_shield_api_requests_total`, `focus_shield_api_request_duration_seconds`).
- **React Web UI (`services/web-ui/`)**: Built Vite + React 18 + TypeScript + Recharts + Tailwind CSS dashboard (`FilterBar`, `KpiCards`, clickable `DailyTrendChart`, clickable `CategoryBarChart`, `AppBreakdownTable`, `RawSessionDrawer` backed by ClickHouse, and header Swagger UI link), containerized via multi-stage Node 20 → `nginx` (`:3000`) proxying `/v1/*`, `/health`, `/ready`, `/docs`, `/redoc`, and `/openapi.json` to `focus-shield-api:8000`.
- **Local Stack & E2E Script**: Expanded `infra/local/docker-compose.yml` to 7 services and added `scripts/verify_m2_olap_api.sh` plus `Makefile` targets (`ui-*`, `verify-m2`).

## Key Decisions & Trade-offs
- **Pure rollup engine decoupled from Airflow SDK**: Keeping SQL, transactional upserts, and quality assertions in `focus_shield_airflow` (separate from the thin DAG file) lets `ruff`, strict `mypy`, and `pytest` execute in `<1s` locally without installing `apache-airflow` into `.venv`.
- **Single-container Airflow (`LocalExecutor`)**: Avoids a multi-container Celery/Redis footprint locally (~600 MB RAM) while maintaining exact `LocalExecutor` parity with `docs/SPEC.md` and M4 `k3s`/Helm.
- **First-class OpenAPI 3.1 / Swagger UI**: Added explicit tag groups, realistic query examples, `ErrorEnvelope` response schemas, and an nginx proxy path (`/docs`) so reviewers and interviewers can test every endpoint interactively from the browser.

## Verification Evidence
- `.venv/bin/ruff check .` → `All checks passed!`
- `.venv/bin/mypy libs services` → `Success: no issues found in 39 source files`
- `.venv/bin/pytest` → `34 passed in 0.65s`
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → ESLint 0 errors; `tsc -b && vite build` succeeded (`dist/` built cleanly)
- `scripts/verify_m2_olap_api.sh` → `PASS`:
  - All 7 containers healthy; 3 UTC days seeded (`20` + `20` + `21` ClickHouse rows).
  - Airflow `daily_screentime_rollup` succeeded for `2026-12-12`, `2026-12-13`, and `2026-12-14`.
  - Duplicate Airflow rerun for `2026-12-14` verified idempotency and cross-table reconciliation (`device=category=app=47593s` across 11 app rows).
  - Verified `/health`, `/ready`, `/metrics`, `/openapi.json`, `/docs`, `/v1/*`, `400 INVALID_DATE_RANGE`, and nginx proxy at `http://localhost:3000`.
- `scripts/verify_m1_poc.sh` → `PASS` (zero regression on M1 ingestion & midnight split).
- Browser UI & Swagger check (`http://localhost:3000` & `http://localhost:3000/docs`) → `PASS` (0 console errors, HTTP 200 on all requests, KPI cards, charts, app table, ClickHouse raw session drawer, and Swagger UI verified).

## Lessons Learned / Next Slice
- **ClickHouse JOIN column naming**: `SELECT b.device_id` in ClickHouse JOIN queries returns qualified column name `b.device_id` unless explicitly aliased with `AS device_id`. Always alias joined columns explicitly when mapping rows to dicts.
- **Airflow task logging**: Never call `logging.basicConfig(..., force=True)` inside Airflow task code — it removes Airflow's task log handler and hides Python tracebacks. Use a named logger (`logging.getLogger(service_name)`) instead.
- **Next Slice (M3)**: Expand `services/generator` to 5 mock sources (`ios-screentime-mock`, `macos-window-mock`, `browser-ext-mock`, `chat-ping-mock`, `calendar-mock`), add Prometheus + Grafana Ops dashboards (`infra/local/prometheus/`, `infra/local/grafana/`), and build `scripts/verify_m3_resilience.sh` (duplicate-batch idempotency + poison-pill DLQ chaos test).
