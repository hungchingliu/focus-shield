# ADR-0002: Python/FastAPI Stack, Canonical Interval Events, and Separate React + Grafana UIs

- **Status**: Accepted
- **Date**: 2026-12-14

## Context
Three foundational application design choices affect every service in FocusShield:
1. Whether to build the serving API in Spring Boot (matching prior work) or Python.
2. Whether raw Screen Time telemetry should use interval events `(app, started_at, ended_at, duration_sec)` or live heartbeat pings `(app, observed_at)`.
3. How to separate product analytics UI from engineering observability dashboards.

## Decision
1. **Unified Python 3.11+ stack managed with `uv`**:
   - **FastAPI + Pydantic v2 + SQLAlchemy 2.0 (`asyncpg`) + `clickhouse-connect` + `structlog` + `prometheus-client`**.
   - All services (`generator`, `etl-worker`, `airflow`, `api`) share a single dependency-light `libs/contracts/` package (`focus_shield.contracts`), eliminating schema drift while preserving Spring Boot–equivalent layered design (Router → Service → Repository, DI, OpenAPI, health probes, Prometheus metrics) at ~5x lower container memory overhead.
2. **Canonical Interval Events in a Unified Envelope**:
   - Every raw event stores `(started_at, ended_at, duration_sec)` plus an extensible `metadata` JSON field.
   - Intervals minimize ClickHouse storage (10–100x fewer rows than periodic pings), avoid fragile gaps-and-islands sessionization SQL in Airflow, and match real Screen Time / ActivityWatch exports.
   - Midnight UTC–crossing intervals are split deterministically in `etl-worker` with `uuid5` child IDs to preserve exact daily rollups and idempotency.
   - Future live-ping sources can normalize into fixed-width intervals in `etl-worker` without any ClickHouse schema migration.
3. **Separate React Product UI and Grafana Ops UI**:
   - **React (`services/web-ui/`, Vite + React + TypeScript + Recharts + Tailwind CSS)** serves end-user Screen Time analytics: daily trend line chart, category/app bar chart, and clickable drill-down table (backed by hybrid PostgreSQL summaries + ClickHouse raw interval drill-down).
   - **Grafana + Prometheus** remains dedicated to engineering observability and pipeline operations (ingestion throughput, batch latency, API latency, DLQ depth, validation errors).

## Consequences
- **Positive**: Fast vertical-slice iteration with AI coding agents, shared typed contracts across the entire pipeline, clean separation of product UI vs. ops observability, and zero schema migration when scaling from 1 mock source to 5+ or live sources.
- **Trade-offs**: Maintaining a small TypeScript/Vite package alongside the Python workspace adds a lightweight Node build step in CI, which is worth the clearer product presentation and interview demo value.
