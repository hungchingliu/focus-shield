# M0 — Specification, ADRs & Antigravity Harness

- **Date**: 2026-12-14
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m0-plan.md`

## Goal
Establish a concrete, executable specification (`docs/SPEC.md`), foundational ADRs, reusable Antigravity customizations, and the root repository harness before writing service code in M1.

## What Was Built
- `docs/SPEC.md`: Full technical contract covering exact AWS/LocalStack/ClickHouse/PostgreSQL resource names, canonical interval `RawActivityEvent` schema, ClickHouse `ReplacingMergeTree` & PostgreSQL DDLs, Airflow `daily_screentime_rollup` DAG SQL, hybrid FastAPI routes, React v1 dashboard scope, structured JSON logging (`structlog`), Prometheus metrics, and M1–M5 acceptance gates.
- `docs/adr/0001-aws-oss-stack-and-cost-model.md`: Documents the low-cost AWS (`us-east-1`) S3 + SQS/DLQ + single EC2 Graviton `k3s`/Helm strategy and LocalStack local testing parity.
- `docs/adr/0002-python-fastapi-intervals-and-react-ui.md`: Documents the unified Python/`uv`/FastAPI stack with shared Pydantic v2 contracts, canonical interval events (vs. raw pings), and separation of React product UI from Grafana ops observability.
- `.agents/skills/devlog-commit/SKILL.md`: Custom Antigravity skill enforcing verification gates, artifact archiving, and milestone devlogs.
- `AGENTS.md`: Aligned repo boundaries and verification commands with `uv`, React UI, and the closeout skill.
- `pyproject.toml`, `Makefile`, `.gitignore`: Root tooling harness including `ruff` (`T20` enforcing zero bare `print()`), strict `mypy`, and `pytest` configuration.

## Key Decisions & Trade-offs
- **Pivoted POC domain to Apple Screen Time–style activity tracking** (`app_name`, `title`, `category`, `device_id`, `started_at`, `ended_at`, `duration_sec`) rather than forcing cybersecurity Attack/Exposure scoring upfront; composite indices can be added cleanly in a dedicated table later.
- **Canonical interval events** chosen over raw heartbeat pings to keep ClickHouse storage compact and Airflow SQL clean, with midnight UTC splitting (`uuid5` child IDs) for exact daily rollups.
- **Idempotency & DLQ baked into the spec from day 1**: `ReplacingMergeTree`, SQS DLQ (`maxReceiveCount=3`), and PostgreSQL `ON CONFLICT DO UPDATE`.

## Verification Evidence
- Validated all M0 files against `AGENTS.md` boundaries (no `.env`, secrets, or `.jsonl.gz` files).
- Verified `pyproject.toml` parses cleanly with Python's `tomllib` and `Makefile` targets render via `make help`.
- Inspected local toolchain readiness for M1: `Docker.app` installed (needs launching before M1), `node` v20.17.0 & `npm` ready, `uv` to be installed before M1 dependency sync.

## Lessons Learned / Next Slice
- Running a `/grill-me` design interview before drafting `docs/SPEC.md` surfaced two high-leverage pivots early (Screen Time domain simplification + interval vs. ping data model) with zero wasted code.
- **Next Slice (M1)**: Build `libs/contracts`, `infra/local` (LocalStack S3/SQS/DLQ + ClickHouse), `services/generator` (`ios-screentime-mock`), `services/etl-worker`, and `scripts/verify_m1_poc.sh`.
