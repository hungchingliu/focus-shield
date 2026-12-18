#!/usr/bin/env bash
set -euo pipefail

LOCALSTACK_URL="${AWS_ENDPOINT_URL:-http://localhost:4566}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"
API_URL="${API_URL:-http://localhost:${API_PORT:-8000}}"
AIRFLOW_URL="${AIRFLOW_URL:-http://localhost:${AIRFLOW_PORT:-8080}}"
WEB_UI_URL="${WEB_UI_URL:-http://localhost:${WEB_UI_PORT:-3000}}"
BACKFILL_DAYS="${BACKFILL_DAYS:-30}"
EVENTS_PER_SOURCE="${EVENTS_PER_SOURCE:-5}"

if [ -x ".venv/bin/focus-shield-generate" ]; then
  GEN_CMD=".venv/bin/focus-shield-generate"
else
  GEN_CMD="uv run focus-shield-generate"
fi

if [ -x ".venv/bin/python" ]; then
  PY_CMD=".venv/bin/python"
else
  PY_CMD="python3"
fi

if command -v docker >/dev/null 2>&1; then
  DOCKER_CMD="docker"
elif [ -x "/Applications/Docker.app/Contents/Resources/bin/docker" ]; then
  DOCKER_CMD="/Applications/Docker.app/Contents/Resources/bin/docker"
else
  echo "[verify-m6] FAIL: docker CLI not found" >&2
  exit 1
fi

ch_query() {
  curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "$1" \
    "${CLICKHOUSE_URL}/"
}

echo "[verify-m6] 1/5 Checking health of local FocusShield services..."
curl -fsS "${LOCALSTACK_URL}/_localstack/health" >/dev/null
curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
"${DOCKER_CMD}" exec focus-shield-postgres psql -U focus_shield -d focus_shield -tAc "SELECT 1" >/dev/null
for _ in $(seq 1 30); do
  if curl -fsS "${AIRFLOW_URL}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS "${AIRFLOW_URL}/health" >/dev/null
curl -fsS "${API_URL}/ready" >/dev/null
curl -fsS "${WEB_UI_URL}/" >/dev/null
echo "[verify-m6] All required local services are healthy."

END_DATE="$(date -u +%Y-%m-%d)"
START_DATE="$(${PY_CMD} -c "from datetime import date, timedelta; print((date.fromisoformat('${END_DATE}') - timedelta(days=${BACKFILL_DAYS} - 1)).isoformat())")"
RUN_TAG="m6-$(date -u +%Y%m%dT%H%M%SZ)"

echo "[verify-m6] 2/5 Generating ${BACKFILL_DAYS}-day realistic 5-source backfill (${START_DATE}..${END_DATE})..."
AWS_ENDPOINT_URL="${LOCALSTACK_URL}" \
AWS_REGION="${AWS_REGION:-us-east-1}" \
AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID:-test}" \
AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY:-test}" \
${GEN_CMD} \
  --date "${END_DATE}" \
  --days "${BACKFILL_DAYS}" \
  --count "${EVENTS_PER_SOURCE}" \
  --source all \
  --profile realistic \
  --seed 606 \
  --batch-id "${RUN_TAG}" >/dev/null

echo "[verify-m6] 3/5 Waiting for ETL worker to ingest all ${BACKFILL_DAYS} date partitions & 5 sources into ClickHouse..."
DISTINCT_DATES=0
DISTINCT_SOURCES=0
TOTAL_ROWS=0
for _ in $(seq 1 90); do
  DISTINCT_DATES=$(ch_query "SELECT uniqExact(event_date) FROM focus_shield.raw_activity_events FINAL WHERE batch_id LIKE '${RUN_TAG}-%' AND event_date BETWEEN toDate('${START_DATE}') AND toDate('${END_DATE}')" | tr -d '[:space:]')
  DISTINCT_SOURCES=$(ch_query "SELECT uniqExact(source) FROM focus_shield.raw_activity_events FINAL WHERE batch_id LIKE '${RUN_TAG}-%'" | tr -d '[:space:]')
  TOTAL_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id LIKE '${RUN_TAG}-%'" | tr -d '[:space:]')
  if [ "${DISTINCT_DATES}" -ge "${BACKFILL_DAYS}" ] && [ "${DISTINCT_SOURCES}" -eq 5 ]; then
    break
  fi
  sleep 2
done

if [ "${DISTINCT_DATES}" -lt "${BACKFILL_DAYS}" ] || [ "${DISTINCT_SOURCES}" -ne 5 ]; then
  echo "[verify-m6] FAIL: Expected ${BACKFILL_DAYS} dates across 5 sources, got dates=${DISTINCT_DATES}, sources=${DISTINCT_SOURCES}, rows=${TOTAL_ROWS}" >&2
  exit 1
fi
echo "[verify-m6] Verified ClickHouse ingested ${TOTAL_ROWS} rows across ${DISTINCT_DATES} dates and ${DISTINCT_SOURCES} sources."

echo "[verify-m6] 4/5 Running Airflow daily_screentime_rollup with auto_discover=true..."
"${DOCKER_CMD}" exec focus-shield-airflow \
  airflow dags test daily_screentime_rollup --conf '{"auto_discover": true, "lookback_hours": 24}' >/dev/null
echo "[verify-m6] Airflow auto_discover rollup and quality reconciliation succeeded."

echo "[verify-m6] 5/5 Verifying FastAPI ${BACKFILL_DAYS}-day trends & category breakdown consistency..."
TRENDS_JSON=$(curl -fsS "${API_URL}/v1/trends/daily?from=${START_DATE}&to=${END_DATE}")
CATS_JSON=$(curl -fsS "${API_URL}/v1/breakdown/categories?from=${START_DATE}&to=${END_DATE}")

${PY_CMD} - "${BACKFILL_DAYS}" "${TRENDS_JSON}" "${CATS_JSON}" <<'PY'
import json, sys

expected_days = int(sys.argv[1])
trends = json.loads(sys.argv[2])
cats = json.loads(sys.argv[3])

trend_items = trends["items"]
assert len(trend_items) == expected_days, (
    f"Expected {expected_days} daily trend points, got {len(trend_items)}"
)
trend_total = sum(int(pt["total_duration_sec"]) for pt in trend_items)
cat_total = int(cats["total_duration_sec"])
assert trend_total > 0, "Expected non-zero total screen time across backfill range"
assert trend_total == cat_total, (
    f"Cross-table mismatch: trends sum ({trend_total}s) != categories sum ({cat_total}s)"
)
print(
    f"[verify-m6] Verified {len(trend_items)} daily trend points "
    f"({trend_total}s total, matched across device & category tables)."
)
PY

echo "[verify-m6] PASS: M6 ${BACKFILL_DAYS}-day realistic backfill and Airflow auto_discover rollup verified!"
