# M10 Walkthrough — Alert Analytics, Option A Rules & Mitigation Playbook

## Summary of Changes

### 1. Option A Behavioral Alert Rules (`libs/contracts/`, `services/stream-worker/`)
- Added `AlertDomain` (`attention`, `focus_hygiene`, `recovery`) and `get_alert_domain()` in `libs/contracts/focus_shield/contracts/streaming.py`.
- Upgraded `SlidingWindowAlertEngine` in `services/stream-worker/src/focus_shield_stream/alert_engine.py`:
  - **`ping_burst`** (`focus_hygiene`): ignores `Productivity -> Productivity` tab switches; tracks distraction/chat interruptions (≥ 6 in 10m warning, ≥ 12 critical). Reduced daily false positives from ~9/day to 0–1/day on real Mac+Chrome usage.
  - **`late_night_guard`** (`recovery`): requires ≥ 180s cumulative quiet-hours (`23:00–06:00 Asia/Taipei`) distraction in a 15m rolling window, suppressing accidental < 3m glances.
  - **`daily_distraction_budget`** (`attention`): cross-device cumulative `Social + Entertainment` cap per Taipei calendar day (`60m` warning / `120m` critical, deduplicated per severity per day).
  - **`marathon_screen_fatigue`** (`recovery`): continuous active screen time per device across all categories (`90m` warning / `150m` critical; resets after > 5m idle gap).

### 2. Long-Term Gold Alert Table & Airflow Pipeline (`infra/`, `services/airflow/`)
- Added `daily_alert_summary` DDL to `infra/local/postgres/02-init-focus-shield.sql` and idempotent table initialization in `services/airflow/src/focus_shield_airflow/sql.py`.
- Added `rollup_alerts_for_dates()` in `services/airflow/src/focus_shield_airflow/rollup.py` and wired `rollup_alerts_to_postgres` into `services/airflow/dags/daily_screentime_rollup.py` immediately before `prune_stale_alerts`.
- Guarded historical backfills: dates with 0 rows in raw `focus_alerts` (already pruned past 7d) skip `DELETE` so preserved Gold summaries are never erased.

### 3. Read-Only Trends & Mitigation API (`services/api/`)
- Added `PostgresAnalyticsRepository.get_alert_summary_rows()` combining `daily_alert_summary` (long-term history) with live `focus_alerts` (fresh unrolled dates within the 7d window).
- Built `services/api/src/focus_shield_api/insights.py`:
  - `build_alert_trends()` — zero-filled multi-series daily counts, equal-length prior-period `% delta`, peak local hour, and per-rule summary.
  - `build_focus_insights()` — Focus Health Score (`0–100` + `A+`–`F` grade) and prioritized evidence-backed `MitigationRecommendation` cards.
- Exposed `GET /v1/alerts/trends` and `GET /v1/insights/summary` in `services/api/src/focus_shield_api/app.py`.

### 4. React Web UI (`services/web-ui/`)
- Added top-level `Overview` | `Alerts & Insights` tabs in `services/web-ui/src/App.tsx`.
- Built `FocusInsightsHeader.tsx`, `AlertTrendsChart.tsx` (multi-series Recharts line chart + domain filters + trigger breakdown grid), and `MitigationPlaybook.tsx` (evidence callout, culprit app chips, `localStorage`-persisted Next Steps checklist, and measurable goal footer).
- Added `Day (MM-DD) / Range` cross-filtering to `CategoryBarChart.tsx` (and backported the standalone fix via `git worktree` onto frozen AWS demo release `v1.0.1`).

## Verification Evidence
- `ruff check .` → **All checks passed!**
- `mypy libs services` → **Success: no issues found in 77 source files**
- `pytest` → **82 passed** (including new tests for all 5 Option A alert rules, `rollup_alerts_for_dates`, `build_alert_trends`, `build_focus_insights`, and API routes)
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → **PASS**
- `bash scripts/verify_m10_insights.sh` (live personal stack, Dec 21–27 real telemetry):
  - `GET /ready` → `{"status": "ok", "postgres": "ok", "clickhouse": "ok"}`
  - `GET /v1/alerts/trends` → `83 alert(s) across 7 days, 5 active rule(s)`
  - `GET /v1/insights/summary` → `5 mitigation card(s)` across all 3 domains
  - PostgreSQL `daily_alert_summary` populated automatically by scheduled Airflow runs (`doomscrolling_streak`, `late_night_guard`, `ping_burst`, `daily_distraction_budget`, `marathon_screen_fatigue`).
