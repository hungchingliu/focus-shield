#!/usr/bin/env bash
set -euo pipefail

LOCALSTACK_URL="${AWS_ENDPOINT_URL:-http://localhost:4566}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"
API_URL="http://localhost:${API_PORT:-8000}"
AIRFLOW_URL="http://localhost:${AIRFLOW_PORT:-8080}"
WEB_UI_URL="http://localhost:${WEB_UI_PORT:-3000}"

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
  echo "[verify-m2] FAIL: docker CLI not found in PATH or Docker.app" >&2
  exit 1
fi

ch_query() {
  curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "$1" \
    "${CLICKHOUSE_URL}/"
}

pg_query() {
  "${DOCKER_CMD}" exec focus-shield-postgres psql -U focus_shield -d focus_shield -tAc "$1"
}

echo "[verify-m2] 1/7 Checking health of LocalStack, ClickHouse, Postgres, Airflow, FastAPI, and Web UI..."
curl -fsS "${LOCALSTACK_URL}/_localstack/health" >/dev/null
curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
pg_query "SELECT 1" >/dev/null
for _ in $(seq 1 30); do
  if curl -fsS "${AIRFLOW_URL}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS "${AIRFLOW_URL}/health" >/dev/null
curl -fsS "${API_URL}/health" >/dev/null
curl -fsS "${API_URL}/ready" >/dev/null
curl -fsS "${WEB_UI_URL}/" >/dev/null
echo "[verify-m2] All 7 local services are healthy."

RUN_TAG="m2-$(date -u +%Y%m%dT%H%M%SZ)"
DATES=("2026-12-12" "2026-12-13" "2026-12-14")
PROFILES=("normal" "heavy_sns" "midnight_crossover")
SEEDS=(101 202 303)
EXPECTED_ROWS=(20 20 21)

echo "[verify-m2] 2/7 Seeding 3 UTC days of Screen Time logs into S3 -> SQS -> ETL -> ClickHouse..."
for idx in 0 1 2; do
  dt="${DATES[$idx]}"
  prof="${PROFILES[$idx]}"
  seed="${SEEDS[$idx]}"
  expected="${EXPECTED_ROWS[$idx]}"
  batch_id="${RUN_TAG}-${dt}"

  ${GEN_CMD} \
    --date "${dt}" \
    --count 20 \
    --profile "${prof}" \
    --seed "${seed}" \
    --batch-id "${batch_id}"

  actual=0
  for _ in $(seq 1 30); do
    actual=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${batch_id}'" | tr -d '[:space:]')
    if [ "${actual}" -eq "${expected}" ]; then
      break
    fi
    sleep 1
  done
  if [ "${actual}" -ne "${expected}" ]; then
    echo "[verify-m2] FAIL: Batch ${batch_id} expected ${expected} rows in ClickHouse, got ${actual}" >&2
    exit 1
  fi
  echo "[verify-m2]   Ingested ${dt} (${prof}): ${actual} rows in ClickHouse."
done

echo "[verify-m2] 3/7 Running Airflow DAG 'daily_screentime_rollup' for 2026-12-12, 2026-12-13, 2026-12-14..."
for dt in "${DATES[@]}"; do
  "${DOCKER_CMD}" exec focus-shield-airflow airflow dags test daily_screentime_rollup "${dt}" >/dev/null
  echo "[verify-m2]   Airflow rollup succeeded for ${dt}."
done

echo "[verify-m2] 4/7 Re-running Airflow DAG for 2026-12-14 to verify PostgreSQL ON CONFLICT idempotency..."
BEFORE_SUM=$(pg_query "SELECT COALESCE(SUM(total_duration_sec), 0) FROM daily_device_summary WHERE metric_date = '2026-12-14'")
BEFORE_APPS=$(pg_query "SELECT COUNT(*) FROM daily_app_summary WHERE metric_date = '2026-12-14'")

"${DOCKER_CMD}" exec focus-shield-airflow airflow dags test daily_screentime_rollup 2026-12-14 >/dev/null

AFTER_SUM=$(pg_query "SELECT COALESCE(SUM(total_duration_sec), 0) FROM daily_device_summary WHERE metric_date = '2026-12-14'")
AFTER_APPS=$(pg_query "SELECT COUNT(*) FROM daily_app_summary WHERE metric_date = '2026-12-14'")
CAT_SUM=$(pg_query "SELECT COALESCE(SUM(total_duration_sec), 0) FROM daily_category_summary WHERE metric_date = '2026-12-14'")
APP_SUM=$(pg_query "SELECT COALESCE(SUM(total_duration_sec), 0) FROM daily_app_summary WHERE metric_date = '2026-12-14'")

if [ "${BEFORE_SUM}" != "${AFTER_SUM}" ] || [ "${BEFORE_APPS}" != "${AFTER_APPS}" ]; then
  echo "[verify-m2] FAIL: Idempotency violation on rerun (${BEFORE_SUM}/${BEFORE_APPS} -> ${AFTER_SUM}/${AFTER_APPS})" >&2
  exit 1
fi
if [ "${AFTER_SUM}" -le 0 ] || [ "${AFTER_SUM}" != "${CAT_SUM}" ] || [ "${AFTER_SUM}" != "${APP_SUM}" ]; then
  echo "[verify-m2] FAIL: Cross-table duration mismatch (device=${AFTER_SUM}, cat=${CAT_SUM}, app=${APP_SUM})" >&2
  exit 1
fi
echo "[verify-m2] Verified idempotency & reconciliation: device=category=app=${AFTER_SUM}s across ${AFTER_APPS} app rows."

echo "[verify-m2] 5/7 Verifying FastAPI endpoints, OpenAPI/Swagger, ErrorEnvelope, and Prometheus metrics..."
curl -fsS "${API_URL}/openapi.json" | ${PY_CMD} -c '
import json, sys
spec = json.load(sys.stdin)
assert spec["info"]["title"] == "FocusShield Screen Time DataHub API"
assert "/v1/trends/daily" in spec["paths"]
assert "/v1/drilldown/events" in spec["paths"]
'
curl -fsS "${API_URL}/docs" | grep -qi "swagger-ui"

curl -fsS "${API_URL}/v1/devices" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
assert any(d["device_id"] == "iphone-15-pro" for d in data["items"]), data
'

curl -fsS "${API_URL}/v1/trends/daily?from=2026-12-12&to=2026-12-14" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
assert len(data["items"]) == 3, data
'

curl -fsS "${API_URL}/v1/breakdown/categories?from=2026-12-12&to=2026-12-14" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
assert data["total_duration_sec"] > 0 and len(data["items"]) > 0, data
'

curl -fsS "${API_URL}/v1/breakdown/apps?date=2026-12-14" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
assert data["total"] > 0 and len(data["items"]) > 0, data
'

curl -fsS "${API_URL}/v1/drilldown/events?date=2026-12-14&limit=10" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
assert data["total"] >= 20 and len(data["items"]) == 10, data
assert "started_at" in data["items"][0] and "title" in data["items"][0]
'

ERR_STATUS=$(curl -sS -o /tmp/focus_shield_m2_err.json -w "%{http_code}" "${API_URL}/v1/trends/daily?from=2026-12-15&to=2026-12-14")
if [ "${ERR_STATUS}" -ne 400 ]; then
  echo "[verify-m2] FAIL: Expected HTTP 400 for invalid date range, got ${ERR_STATUS}" >&2
  exit 1
fi
${PY_CMD} -c '
import json
data = json.load(open("/tmp/focus_shield_m2_err.json"))
assert data["error"]["code"] == "INVALID_DATE_RANGE", data
'
rm -f /tmp/focus_shield_m2_err.json

METRICS_BODY=$(curl -fsS "${API_URL}/metrics")
echo "${METRICS_BODY}" | grep -q 'focus_shield_api_requests_total{'
echo "${METRICS_BODY}" | grep -q 'focus_shield_api_request_duration_seconds_'
echo "[verify-m2] All FastAPI endpoints, Swagger docs, ErrorEnvelope, and Prometheus metrics verified."

echo "[verify-m2] 6/7 Verifying Web UI container + reverse proxy (/v1/devices & /docs)..."
curl -fsS "${WEB_UI_URL}/" | grep -qi "FocusShield"
curl -fsS "${WEB_UI_URL}/v1/devices" | grep -q "iphone-15-pro"
curl -fsS "${WEB_UI_URL}/docs" | grep -qi "swagger-ui"
echo "[verify-m2] Web UI and nginx API/Swagger proxy verified at ${WEB_UI_URL}."

echo "[verify-m2] 7/7 Checking PostgreSQL daily_device_summary snapshot..."
"${DOCKER_CMD}" exec focus-shield-postgres psql -U focus_shield -d focus_shield -c "
SELECT metric_date, device_id, total_duration_sec, session_count, unique_apps_count, top_category, top_app
FROM daily_device_summary
WHERE metric_date BETWEEN '2026-12-12' AND '2026-12-14'
ORDER BY metric_date;
"

echo "[verify-m2] PASS: M2 OLAP + FastAPI + React Web UI verification succeeded!"
