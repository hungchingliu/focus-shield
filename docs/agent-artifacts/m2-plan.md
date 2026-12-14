# Milestone 2 (M2) Implementation Plan — OLAP Rollups, Serving API & React Web UI

> Archived approved Antigravity plan artifact (machine-local paths normalized to repository-relative paths).

## Goal Description

Complete the analytical serving layer of **FocusShield** end-to-end on top of the M1 ingestion POC (`LocalStack S3/SQS → ETL Worker → ClickHouse`):

1. **PostgreSQL 16 Serving Store**: Provision the three daily relational summary tables defined in `docs/SPEC.md` Section 4.2 (`daily_device_summary`, `daily_category_summary`, `daily_app_summary`) plus a dedicated `airflow` metadata database.
2. **Apache Airflow Daily OLAP Pipeline (`daily_screentime_rollup`)**: Extract deduplicated (`FINAL`) daily rollups from ClickHouse, upsert idempotently into PostgreSQL inside a single transaction (`ON CONFLICT DO UPDATE`), and enforce data-quality invariants (`SUM(category) == SUM(device) == SUM(app)`).
3. **FastAPI Hybrid Serving API (`services/api/`)**: Serve trends, category breakdowns, and daily app summaries from **PostgreSQL** (`asyncpg` + SQLAlchemy 2.0) and deep raw interval drill-down sessions from **ClickHouse** (`FINAL`), with full OpenAPI 3.1 / Swagger UI (`/docs`, `/redoc`, `/openapi.json`), structured JSON logs (`structlog`), Prometheus `/metrics`, health/readiness probes, and the standardized `ErrorEnvelope`.
4. **React Web UI (`services/web-ui/`)**: Build a clean v1 Apple Screen Time–style analytics dashboard (Vite + React 18 + TypeScript + Recharts + Tailwind CSS) featuring date/device filters, KPI cards, clickable Daily Trend Line Chart, clickable Category Bar Chart, Daily App Table, and a Raw Session Drill-down Drawer backed by ClickHouse.
5. **Executable E2E Verification (`scripts/verify_m2_olap_api.sh`)**: Prove multi-day ingestion → Airflow rollup → idempotent Airflow rerun → PostgreSQL reconciliation → FastAPI endpoints + Swagger + error envelope + Prometheus metrics → React lint/build & live container serving.

```mermaid
flowchart LR
    CH[("ClickHouse<br/>raw_activity_events (FINAL)")] -->|"1. Extract daily rollups"| AF["Airflow DAG<br/>daily_screentime_rollup"]
    AF -->|"2. Transactional Upsert<br/>3. Quality Check"| PG[("PostgreSQL 16<br/>daily_*_summary")]
    PG -->|"Trends & Breakdowns"| API["FastAPI<br/>services/api (:8000)"]
    CH -->|"Raw Interval Drill-down"| API
    API -->|"REST JSON (/v1/*)"| UI["React Web UI<br/>services/web-ui (:3000 / :5173)"]
```

---

## Key Architecture & Review Decisions

- **Single-Container Airflow (`LocalExecutor`)**: Runs `apache/airflow:2.10.4-python3.11` backed by PostgreSQL (`airflow` DB) with scheduler + webserver on `:8080` and example DAGs disabled to keep local RAM usage low (~600 MB) while maintaining `LocalExecutor` parity with `docs/SPEC.md` and M4 `k3s`/Helm.
- **Testable Rollup Engine Separation**: Pure ClickHouse rollup SQL, PostgreSQL transactional upserts, and quality checks live in `services/airflow/src/focus_shield_airflow/`, while `services/airflow/dags/daily_screentime_rollup.py` stays a thin DAG wrapper so `ruff`, strict `mypy`, and `pytest` run locally without installing `apache-airflow` into `.venv`.
- **OpenAPI 3.1 & Swagger UI First-Class Support**: Tag groups (`Operations`, `Analytics (PostgreSQL)`, `Drill-down (ClickHouse)`), explicit `response_model`, realistic pre-filled query examples for one-click "Try it out", and documented `400`/`422`/`503` `ErrorEnvelope` responses.
- **Dual React Serving Mode**: Supports both local Vite dev (`:5173`) and a containerized `nginx` build in Docker Compose (`:3000`) reverse-proxying `/v1/*`, `/health`, `/ready`, `/docs`, `/redoc`, and `/openapi.json` to `focus-shield-api:8000`.

---

## Proposed Changes

1. **Workspace & Harness**: `pyproject.toml`, `Makefile`, `.env.example`.
2. **Shared API Contracts (`libs/contracts/`)**: `focus_shield/contracts/api.py`, `__init__.py`, `tests/test_contracts.py`.
3. **PostgreSQL DDLs (`infra/local/postgres/`)**: `01-create-airflow-db.sql`, `02-init-focus-shield.sql`.
4. **Apache Airflow Rollup Service (`services/airflow/`)**: `pyproject.toml`, `src/focus_shield_airflow/{config,logging,sql,rollup}.py`, `dags/daily_screentime_rollup.py`, `Dockerfile`, `entrypoint.sh`, `tests/test_rollup.py`.
5. **FastAPI Hybrid Serving API (`services/api/`)**: `pyproject.toml`, `src/focus_shield_api/{config,logging,metrics,errors,service,app,main}.py`, `repositories/{postgres,clickhouse}.py`, `Dockerfile`, `tests/test_api.py`.
6. **React Web UI (`services/web-ui/`)**: Vite + React 18 + TS + Recharts + Tailwind CSS (`FilterBar`, `KpiCards`, `DailyTrendChart`, `CategoryBarChart`, `AppBreakdownTable`, `RawSessionDrawer`), `Dockerfile`, `nginx.conf`.
7. **Local Stack & Verification**: `infra/local/docker-compose.yml` (7 services) and `scripts/verify_m2_olap_api.sh`.

---

## Verification Plan

- `uv sync && ruff check . && mypy libs services && pytest`
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build`
- `make up && scripts/verify_m1_poc.sh && scripts/verify_m2_olap_api.sh`
- Live browser verification of `http://localhost:3000` and `http://localhost:3000/docs`.
