#!/usr/bin/env bash
# End-to-end verification for M10 (Alert Analytics, Trend Charts & Mitigation Playbook).
set -euo pipefail

API_BASE="${API_BASE:-http://localhost:8000}"
END_DATE="${END_DATE:-$(date +%Y-%m-%d)}"
START_DATE="${START_DATE:-$(python3 -c "from datetime import date, timedelta; print((date.fromisoformat('${END_DATE}') - timedelta(days=6)).isoformat())")}"

echo "==> [1/4] Checking FocusShield API readiness (${API_BASE}/ready)"
curl -fsS "${API_BASE}/ready" | python3 -m json.tool

echo "==> [2/4] Verifying GET /v1/alerts/trends (${START_DATE}..${END_DATE})"
TRENDS_JSON="$(curl -fsS "${API_BASE}/v1/alerts/trends?from=${START_DATE}&to=${END_DATE}")"
echo "${TRENDS_JSON}" | python3 -c "
import json, sys
data = json.load(sys.stdin)
assert len(data['items']) == 7, f'Expected 7 zero-filled daily points, got {len(data[\"items\"])}'
assert 'total_alerts' in data and 'by_rule' in data
print(f\"OK: {data['total_alerts']} alert(s) across {len(data['items'])} days, {len(data['by_rule'])} active rule(s)\")
"

echo "==> [3/4] Verifying GET /v1/insights/summary (${START_DATE}..${END_DATE})"
INSIGHTS_JSON="$(curl -fsS "${API_BASE}/v1/insights/summary?from=${START_DATE}&to=${END_DATE}")"
echo "${INSIGHTS_JSON}" | python3 -c "
import json, sys
data = json.load(sys.stdin)
health = data['health']
recs = data['recommendations']
assert 0 <= health['score'] <= 100
assert len(recs) >= 1
print(f\"OK: Focus Health Score {health['score']}/100 ({health['grade']}), {len(recs)} mitigation card(s)\")
for r in recs:
    print(f\"  - [{r['priority'].upper()}] ({r['domain']}) {r['title']}\")
"

echo "==> [4/4] Verifying PostgreSQL daily_alert_summary Gold table"
DOCKER_BIN="$(command -v docker 2>/dev/null || echo /Applications/Docker.app/Contents/Resources/bin/docker)"
"${DOCKER_BIN}" exec focus-shield-postgres psql -U focus_shield -d focus_shield -c \
  "SELECT metric_date, rule_id, severity, SUM(alert_count) AS alerts FROM daily_alert_summary GROUP BY metric_date, rule_id, severity ORDER BY metric_date DESC, alerts DESC LIMIT 10;"

echo "==> M10 live verification PASSED!"
