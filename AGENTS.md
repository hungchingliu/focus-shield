# FocusShield — Agent Instructions

## Commands
- Sync workspace (preferred): `uv sync` (fallback: `pip install -e ./libs/contracts`)
- Lint & type-check: `make lint` (`ruff check . && mypy libs services`)
- Unit tests: `make test` (or `pytest services/<name>/tests`)
- Frontend check (M2+): `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build`
- Full local stack & smoke test: `make up && scripts/verify_m1_poc.sh`

## Authoritative Docs & Skills
- System architecture, schemas, and exact AWS/ClickHouse/Postgres resource names: @docs/SPEC.md
- Architecture Decision Records: @docs/adr/
- Milestone devlogs & archived artifacts: @docs/devlog/ and @docs/agent-artifacts/
- Milestone closeout skill: `.agents/skills/devlog-commit/SKILL.md`

## Repo-Wide Boundaries
- Python 3.11+ (`uv`) with Pydantic v2 models in `libs/contracts/` (`focus_shield.contracts`).
- `libs/contracts/` must stay dependency-light and MUST NOT import from `services/*`.
- Frontend (`services/web-ui/`) is a separate Vite + React + TypeScript app consuming the FastAPI REST API; Grafana is reserved for ops/observability.
- Naming: kebab-case for folders/Docker/AWS/K8s (`focus-shield-*`); snake_case for Python modules, SQL DBs, and Prometheus metrics (`focus_shield_*`).
- Observability: Emit structured JSON logs (`structlog`: `timestamp`, `level`, `service`, `event`, `batch_id`, `source`); never use bare `print()` in service code.
- Do not commit `.env`, secrets, or generated `.jsonl.gz` test files.

## Verification Gate
- Start feature slices in Planning mode and wait for approval before editing files.
- Before marking a task done, run `ruff check .`, `mypy libs services`, and `pytest` on all modified packages; do not report success if checks fail.
- Close each milestone using `.agents/skills/devlog-commit/SKILL.md` to archive plan/walkthrough artifacts and record a devlog entry.
