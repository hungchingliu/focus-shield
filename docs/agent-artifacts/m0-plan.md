# M0 Implementation Plan — Spec, ADRs & Agent Harness (Archived)

- **Milestone**: M0 — Foundation
- **Date**: 2026-12-14
- **Approval**: Approved by user after interactive `/grill-me` architecture review

## Goal
Establish an unambiguous, agent-ready technical specification (`docs/SPEC.md`), foundational Architecture Decision Records (`docs/adr/`), the Antigravity co-development skill (`.agents/skills/devlog-commit/SKILL.md`), and the root repo harness so M1–M4 can be built as clean, verifiable vertical slices.

## Locked Design Decisions (from `/grill-me`)
- **Domain (M1–M2)**: Apple Screen Time–style activity tracking (`app_name`, `title`, `category`, `device_id`, `started_at`, `ended_at`, `duration_sec`, `metadata` JSON). Composite focus/distraction indices deferred cleanly to a later phase.
- **Event Format**: **Intervals** (`started_at`, `ended_at`, `duration_sec`) as the canonical schema, with midnight-crossing intervals split cleanly in `etl-worker` so UTC daily rollups are exact. Future ping-based collectors normalize into intervals before/at ETL with zero schema change.
- **Schema Strategy**: Unified canonical envelope + JSON `metadata` (`ReplacingMergeTree` in ClickHouse keyed by `(event_date, source, device_id, event_id)`).
- **Serving & Drill-Down**: Hybrid FastAPI — daily totals, category/app breakdowns, and composed summaries from **PostgreSQL** (`ON CONFLICT DO UPDATE` from Airflow), plus partition-pruned raw-event drill-down from **ClickHouse**.
- **Stack**: Python 3.11+ (`uv`, FastAPI, Pydantic v2, SQLAlchemy 2.0 `asyncpg`, `clickhouse-connect`, `structlog`, `prometheus-client`, `ruff`, `mypy`, `pytest`); separate React UI (`services/web-ui/`, Vite + React + TypeScript + Recharts + Tailwind CSS); **Grafana + Prometheus** for ops/observability.
- **Local vs. AWS**: **LocalStack** (S3 + SQS + DLQ) locally; **AWS `us-east-1`** (lowest-cost region) with managed S3 + SQS/DLQ + IAM + single EC2 Graviton (`t4g.medium`/`t4g.large`) running `k3s` + Helm + Terraform + GitHub Actions in M4.

## Planned Files
- `docs/SPEC.md`
- `docs/adr/0001-aws-oss-stack-and-cost-model.md`
- `docs/adr/0002-python-fastapi-intervals-and-react-ui.md`
- `.agents/skills/devlog-commit/SKILL.md`
- `AGENTS.md` (alignment for `uv`, React UI, and `devlog-commit` skill)
- `pyproject.toml`, `Makefile`, `.gitignore`
- `docs/agent-artifacts/m0-plan.md`, `docs/devlog/m0-foundation.md`
