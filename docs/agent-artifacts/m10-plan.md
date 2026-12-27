# M10 Plan — Alert Analytics, Trend Charts & Actionable Mitigation Insights (Archived)

> Selected scope: **Option A** (behavioral domains, tightened `ping_burst` + `late_night_guard`, new `daily_distraction_budget` + `marathon_screen_fatigue`, `daily_alert_summary` Gold table, read-only trends/insights API, and two-tab `Alerts & Insights` React UI + `Day/Range` cross-filtering).

## Goal
Transform FocusShield's Hot-Path real-time alerts from a transient notification feed into an analytical feedback loop:
1. Preserve long-term alert history (`7d / 14d / 30d+`) in a compact PostgreSQL Gold table (`daily_alert_summary`) **before** Airflow prunes raw `focus_alerts` after 7 days.
2. Upgrade real-time alert rules into 3 behavioral domains (`Attention`, `Focus Hygiene`, `Recovery`), eliminating productive-tab `ping_burst` noise and short `late_night_guard` glances while adding cross-device `daily_distraction_budget` and `marathon_screen_fatigue`.
3. Visualize daily alert trends over time with a multi-series **Alert Trends Line Chart** synced to the dashboard date range and device filter.
4. Surface a deterministic, evidence-backed **Focus Health Score (0–100)** and concrete **Mitigation Playbook / Next Steps** tied directly to observed trigger rules, culprit apps, and peak distraction windows (`Asia/Taipei`).

## Architecture
```mermaid
flowchart LR
  SW["stream-worker (5 Option A Rules)"] --> FA["PostgreSQL: focus_alerts (7d raw retention)"]
  FA -->|"Airflow: rollup_alerts_to_postgres (Asia/Taipei)"| DAS["PostgreSQL: daily_alert_summary (long-term Gold)"]
  FA -->|"Airflow: prune_stale_alerts (> 7d)"| PRUNE["Delete stale raw alerts"]
  DAS -->|"GET /v1/alerts/trends & /v1/insights/summary"| API["FastAPI (Read-Only App Plane)"]
  FA -->|"Live unrolled today overlay"| API
  DCS["daily_category_summary + daily_device_summary"] --> API
  API --> UI["React Web UI: Overview + Alerts & Insights Tabs"]
```

## Deliverables
- **Shared Contracts** (`libs/contracts/`): `AlertDomain`, extended `AlertRuleId`, `AlertTrendPoint`, `AlertRuleSummary`, `AlertTrendsResponse`, `MitigationPriority`, `MitigationRecommendation`, `FocusScoreBreakdown`, `FocusInsightsResponse`.
- **Stream Alert Engine** (`services/stream-worker/`): Option A 5-rule sliding-window engine with productive-tab suppression, cumulative late-night duration threshold, cross-device daily distraction budget, and continuous screen fatigue tracking.
- **PostgreSQL + Airflow** (`infra/`, `services/airflow/`): `daily_alert_summary` Gold table + `rollup_alerts_to_postgres` task wired before `prune_stale_alerts` (safely preserving already-pruned historical dates during backfills).
- **Read-Only API** (`services/api/`): `GET /v1/alerts/trends` and `GET /v1/insights/summary` with hybrid Gold + live `focus_alerts` merging and deterministic mitigation engine (`insights.py`).
- **Web UI** (`services/web-ui/`): Two-tab `Overview` | `Alerts & Insights` navigation, `FocusInsightsHeader`, `AlertTrendsChart`, `MitigationPlaybook` (with `localStorage` adopted checklist), and `Day / Range` cross-filtering on `CategoryBarChart`.
- **Live Verification**: `scripts/verify_m10_insights.sh`.
