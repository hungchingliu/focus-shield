# M10 — Alert Analytics, Option A Rules & Actionable Mitigation Insights

- **Date**: 2026-12-27
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m10-plan.md`, `docs/agent-artifacts/m10-walkthrough.md`

## Goal
Turn FocusShield's Hot-Path real-time alerts from a transient notification feed into a long-term analytical feedback loop with high-signal behavioral rules, preserved daily alert trend charts, a Focus Health Score, and concrete evidence-backed mitigation playbooks.

## What Was Built
- **Contracts (`libs/contracts/focus_shield/contracts/`)**: Added `AlertDomain` (`attention`, `focus_hygiene`, `recovery`), extended `AlertRuleId` with `daily_distraction_budget` and `marathon_screen_fatigue`, and added strict Pydantic v2 models for alert trends and focus insights.
- **Stream Alert Engine (`services/stream-worker/src/focus_shield_stream/alert_engine.py`)**: Upgraded `SlidingWindowAlertEngine` to suppress productive-tab `ping_burst` noise, require ≥ 3m cumulative quiet-hours duration for `late_night_guard`, track cross-device `daily_distraction_budget` in `Asia/Taipei`, and detect `marathon_screen_fatigue` (90m/150m continuous active screen time).
- **Gold Table & Airflow (`infra/local/postgres/02-init-focus-shield.sql`, `services/airflow/`)**: Added `daily_alert_summary` and wired `rollup_alerts_to_postgres` before `prune_stale_alerts` (7-day raw alert retention), preserving 14d/30d+ history even across backfills.
- **Read-Only Analytics API (`services/api/src/focus_shield_api/{insights.py,repositories/postgres.py,service.py,app.py}`)**: Exposed `GET /v1/alerts/trends` (Gold + live today hybrid merge) and `GET /v1/insights/summary` (deterministic Focus Health Score + prioritized mitigation playbooks).
- **Web UI (`services/web-ui/src/`)**: Added two-tab `Overview` | `Alerts & Insights` navigation (`FocusInsightsHeader.tsx`, `AlertTrendsChart.tsx`, `MitigationPlaybook.tsx`) and `Day (MM-DD) / Range` cross-filtering on `CategoryBarChart.tsx` (also backported to frozen AWS demo release `v1.0.1` via `git worktree`).
- **Verification Script**: `scripts/verify_m10_insights.sh`.

## Key Decisions & Trade-offs
- **Gold rollup before retention pruning**: Rolling `focus_alerts` into `daily_alert_summary` *before* the 7-day pruning task solves the tension between lean hot-path storage and 30-day trend analytics. Skipping `DELETE` on dates with 0 raw rows prevents historical backfills from erasing already-pruned Gold dates.
- **Hybrid Gold + live query**: FastAPI overlays live `focus_alerts` for recent dates on top of `daily_alert_summary`, so freshly fired alerts show up in trend charts immediately without waiting for the nightly Airflow run.
- **Deterministic mitigation engine + `localStorage` checklist**: Kept the App Plane strictly read-only (`GET`-only) with `$0` LLM cost and 100% unit-testable coaching cards while still letting users track adopted next steps locally.

## Verification Evidence
- `.venv/bin/ruff check . && .venv/bin/mypy libs services` → **PASS** (77 source files, 0 issues)
- `.venv/bin/pytest` → **82 passed**
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → **PASS**
- `bash scripts/verify_m10_insights.sh` → **PASS** (verified all 5 rules firing on real Mac/Chrome/iPhone data, populated `daily_alert_summary`, 83 alerts over 7 days, and 5 live mitigation cards)

## Lessons Learned / Next Slice
- Real multi-day telemetry immediately validated Option A's noise reduction: `ping_burst` dropped from ~9/day to 0–1/day once `Productivity -> Productivity` tab switches were excluded.
- Checking off mitigation steps in `localStorage` alone doesn't prove whether a habit actually reduced alerts or reclaimed time. **M11** will design and implement **Closed-Loop Remediation Efficacy Tracking** (Pre vs Post adoption measurement, time reclaimed, clean-day compliance streaks, chart adoption markers, and automatic escalation when a mitigation stalls).
