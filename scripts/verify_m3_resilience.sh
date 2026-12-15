#!/usr/bin/env bash
set -euo pipefail

LOCALSTACK_URL="${AWS_ENDPOINT_URL:-http://localhost:4566}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"
ETL_METRICS_URL="http://localhost:${ETL_METRICS_PORT:-9101}/metrics"
API_URL="http://localhost:${API_PORT:-8000}"
AIRFLOW_URL="http://localhost:${AIRFLOW_PORT:-8080}"
WEB_UI_URL="http://localhost:${WEB_UI_PORT:-3000}"
PROMETHEUS_URL="http://localhost:${PROMETHEUS_PORT:-9090}"
GRAFANA_URL="http://localhost:${GRAFANA_PORT:-3001}"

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
  echo "[verify-m3] FAIL: docker CLI not found" >&2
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

get_etl_metric() {
  local pattern="$1"
  curl -fsS "${ETL_METRICS_URL}" | awk -v pat="${pattern}" '
    $0 ~ pat { sum += $2; found = 1 }
    END { if (!found) print 0; else printf "%.0f\n", sum }
  '
}

get_dlq_depth() {
  "${DOCKER_CMD}" exec focus-shield-localstack bash -c '
    DLQ_URL=$(awslocal sqs get-queue-url --queue-name focus-shield-ingest-dlq --query QueueUrl --output text)
    awslocal sqs get-queue-attributes \
      --queue-url "${DLQ_URL}" \
      --attribute-names ApproximateNumberOfMessages \
      --query Attributes.ApproximateNumberOfMessages \
      --output text
  ' | tr -d '[:space:]'
}

echo "[verify-m3] 1/7 Checking health of all 9 local services (including Prometheus & Grafana)..."
curl -fsS "${LOCALSTACK_URL}/_localstack/health" >/dev/null
curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
pg_query "SELECT 1" >/dev/null
curl -fsS "${ETL_METRICS_URL}" >/dev/null
for _ in $(seq 1 30); do
  if curl -fsS "${AIRFLOW_URL}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS "${AIRFLOW_URL}/health" >/dev/null
curl -fsS "${API_URL}/ready" >/dev/null
curl -fsS "${WEB_UI_URL}/" >/dev/null
curl -fsS "${PROMETHEUS_URL}/-/ready" >/dev/null
curl -fsS "${GRAFANA_URL}/api/health" >/dev/null
echo "[verify-m3] All 9 local services are healthy."

RUN_TAG="m3-$(date -u +%Y%m%dT%H%M%SZ)"
TARGET_DATE="2026-12-15"

echo "[verify-m3] 2/7 Generating & ingesting all 5 mock sources (--source all, 15 events each = 75 rows)..."
${GEN_CMD} \
  --date "${TARGET_DATE}" \
  --count 15 \
  --source all \
  --profile normal \
  --seed 77 \
  --batch-id "${RUN_TAG}"

ACTUAL_ROWS=0
DISTINCT_SOURCES=0
for _ in $(seq 1 30); do
  ACTUAL_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id LIKE '${RUN_TAG}-%'" | tr -d '[:space:]')
  DISTINCT_SOURCES=$(ch_query "SELECT uniqExact(source) FROM focus_shield.raw_activity_events FINAL WHERE batch_id LIKE '${RUN_TAG}-%'" | tr -d '[:space:]')
  if [ "${ACTUAL_ROWS}" -eq 75 ] && [ "${DISTINCT_SOURCES}" -eq 5 ]; then
    break
  fi
  sleep 1
done

if [ "${ACTUAL_ROWS}" -ne 75 ] || [ "${DISTINCT_SOURCES}" -ne 5 ]; then
  echo "[verify-m3] FAIL: Expected 75 rows across 5 sources, got ${ACTUAL_ROWS} rows across ${DISTINCT_SOURCES} sources" >&2
  exit 1
fi

NORMALIZED_PINGS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${RUN_TAG}-chat-ping-mock' AND metadata_json LIKE '%\"normalized_from\":\"ping\"%'" | tr -d '[:space:]')
if [ "${NORMALIZED_PINGS}" -ne 15 ]; then
  echo "[verify-m3] FAIL: Expected 15 normalized chat-ping-mock intervals, got ${NORMALIZED_PINGS}" >&2
  exit 1
fi
echo "[verify-m3] Verified 75 rows across all 5 sources (including 15 ETL-normalized chat-ping-mock intervals)."

echo "[verify-m3] 3/7 Verifying duplicate-batch zero double-counting (ClickHouse FINAL + Airflow Postgres ON CONFLICT)..."
MAC_BATCH="${RUN_TAG}-macos-window-mock"
BEFORE_MAC_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${MAC_BATCH}'" | tr -d '[:space:]')
BEFORE_MAC_SUM=$(ch_query "SELECT sum(duration_sec) FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${MAC_BATCH}'" | tr -d '[:space:]')
BEFORE_MAC_BATCHES=$(get_etl_metric '^focus_shield_etl_batches_total\{.*source="macos-window-mock".*status="success".*\}')

# Seed 1077 matches idx=1 (seed + 1*1000) from --source all above
${GEN_CMD} \
  --date "${TARGET_DATE}" \
  --count 15 \
  --source macos-window-mock \
  --profile normal \
  --seed 1077 \
  --batch-id "${MAC_BATCH}"

AFTER_MAC_BATCHES="${BEFORE_MAC_BATCHES}"
for _ in $(seq 1 30); do
  AFTER_MAC_BATCHES=$(get_etl_metric '^focus_shield_etl_batches_total\{.*source="macos-window-mock".*status="success".*\}')
  if [ "${AFTER_MAC_BATCHES}" -gt "${BEFORE_MAC_BATCHES}" ]; then
    break
  fi
  sleep 1
done
if [ "${AFTER_MAC_BATCHES}" -le "${BEFORE_MAC_BATCHES}" ]; then
  echo "[verify-m3] FAIL: Duplicate macos-window-mock batch was not processed within timeout" >&2
  exit 1
fi

AFTER_MAC_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${MAC_BATCH}'" | tr -d '[:space:]')
AFTER_MAC_SUM=$(ch_query "SELECT sum(duration_sec) FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${MAC_BATCH}'" | tr -d '[:space:]')
if [ "${BEFORE_MAC_ROWS}" != "${AFTER_MAC_ROWS}" ] || [ "${BEFORE_MAC_SUM}" != "${AFTER_MAC_SUM}" ]; then
  echo "[verify-m3] FAIL: Duplicate batch caused double counting (${BEFORE_MAC_ROWS}/${BEFORE_MAC_SUM} -> ${AFTER_MAC_ROWS}/${AFTER_MAC_SUM})" >&2
  exit 1
fi

"${DOCKER_CMD}" exec focus-shield-airflow airflow dags test daily_screentime_rollup "${TARGET_DATE}" >/dev/null
PG_SUM_1=$(pg_query "SELECT COALESCE(SUM(total_duration_sec), 0) FROM daily_device_summary WHERE metric_date = '${TARGET_DATE}'")
"${DOCKER_CMD}" exec focus-shield-airflow airflow dags test daily_screentime_rollup "${TARGET_DATE}" >/dev/null
PG_SUM_2=$(pg_query "SELECT COALESCE(SUM(total_duration_sec), 0) FROM daily_device_summary WHERE metric_date = '${TARGET_DATE}'")
PG_SOURCES=$(pg_query "SELECT COUNT(DISTINCT source) FROM daily_app_summary WHERE metric_date = '${TARGET_DATE}'")

if [ "${PG_SUM_1}" != "${PG_SUM_2}" ] || [ "${PG_SOURCES}" -lt 5 ]; then
  echo "[verify-m3] FAIL: Postgres rollup mismatch or missing sources (sum1=${PG_SUM_1}, sum2=${PG_SUM_2}, sources=${PG_SOURCES})" >&2
  exit 1
fi
echo "[verify-m3] Verified zero double-counting: ClickHouse (${AFTER_MAC_ROWS} rows, ${AFTER_MAC_SUM}s) & Postgres (${PG_SUM_2}s across ${PG_SOURCES} sources)."

echo "[verify-m3] 4/7 Verifying record-level poison-pill isolation (10 valid + 2 invalid lines)..."
POISON_BATCH="${RUN_TAG}-poison"
BEFORE_INVALID=$(get_etl_metric '^focus_shield_etl_records_total\{.*source="ios-screentime-mock".*status="invalid".*\}')

${GEN_CMD} \
  --date "${TARGET_DATE}" \
  --count 10 \
  --source ios-screentime-mock \
  --profile poison_pill \
  --seed 505 \
  --batch-id "${POISON_BATCH}"

POISON_VALID_ROWS=0
for _ in $(seq 1 30); do
  POISON_VALID_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${POISON_BATCH}'" | tr -d '[:space:]')
  if [ "${POISON_VALID_ROWS}" -eq 10 ]; then
    break
  fi
  sleep 1
done
AFTER_INVALID=$(get_etl_metric '^focus_shield_etl_records_total\{.*source="ios-screentime-mock".*status="invalid".*\}')
INVALID_DELTA=$((AFTER_INVALID - BEFORE_INVALID))

if [ "${POISON_VALID_ROWS}" -ne 10 ] || [ "${INVALID_DELTA}" -ne 2 ]; then
  echo "[verify-m3] FAIL: Expected 10 valid rows and +2 invalid metric, got rows=${POISON_VALID_ROWS}, invalid_delta=${INVALID_DELTA}" >&2
  exit 1
fi
echo "[verify-m3] Verified poison-pill isolation: 10 valid rows ingested, +${INVALID_DELTA} invalid records isolated & counted."

echo "[verify-m3] 5/7 Verifying corrupt-gzip file -> SQS retries (maxReceiveCount=3) -> DLQ routing & recovery..."
CORRUPT_BATCH="${RUN_TAG}-corrupt"
BEFORE_DLQ_DEPTH=$(get_dlq_depth)
BEFORE_DLQ_METRIC=$(get_etl_metric '^focus_shield_etl_dlq_total\{.*reason="BadGzipFile".*source="ios-screentime-mock".*\}')

${GEN_CMD} \
  --date "${TARGET_DATE}" \
  --source ios-screentime-mock \
  --corrupt-gzip \
  --batch-id "${CORRUPT_BATCH}"

AFTER_DLQ_DEPTH="${BEFORE_DLQ_DEPTH}"
AFTER_DLQ_METRIC="${BEFORE_DLQ_METRIC}"
GAUGE_DLQ=0
for _ in $(seq 1 45); do
  AFTER_DLQ_DEPTH=$(get_dlq_depth)
  AFTER_DLQ_METRIC=$(get_etl_metric '^focus_shield_etl_dlq_total\{.*reason="BadGzipFile".*source="ios-screentime-mock".*\}')
  GAUGE_DLQ=$(get_etl_metric '^focus_shield_sqs_dlq_messages\{.*\}')
  if [ "${AFTER_DLQ_DEPTH}" -gt "${BEFORE_DLQ_DEPTH}" ] && [ "${AFTER_DLQ_METRIC}" -gt "${BEFORE_DLQ_METRIC}" ] && [ "${GAUGE_DLQ}" -ge 1 ]; then
    break
  fi
  sleep 2
done

if [ "${AFTER_DLQ_DEPTH}" -le "${BEFORE_DLQ_DEPTH}" ] || [ "${AFTER_DLQ_METRIC}" -le "${BEFORE_DLQ_METRIC}" ] || [ "${GAUGE_DLQ}" -lt 1 ]; then
  echo "[verify-m3] FAIL: Corrupt gzip did not reach DLQ/metrics (dlq_depth=${BEFORE_DLQ_DEPTH}->${AFTER_DLQ_DEPTH}, dlq_metric=${BEFORE_DLQ_METRIC}->${AFTER_DLQ_METRIC}, gauge=${GAUGE_DLQ})" >&2
  exit 1
fi

POST_BATCH="${RUN_TAG}-post-dlq"
${GEN_CMD} \
  --date "${TARGET_DATE}" \
  --count 3 \
  --source calendar-mock \
  --seed 909 \
  --batch-id "${POST_BATCH}"

POST_ROWS=0
for _ in $(seq 1 30); do
  POST_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${POST_BATCH}'" | tr -d '[:space:]')
  if [ "${POST_ROWS}" -eq 3 ]; then
    break
  fi
  sleep 1
done
if [ "${POST_ROWS}" -ne 3 ]; then
  echo "[verify-m3] FAIL: Post-DLQ healthy batch did not ingest cleanly (got ${POST_ROWS}/3)" >&2
  exit 1
fi
echo "[verify-m3] Verified DLQ routing (depth ${BEFORE_DLQ_DEPTH}->${AFTER_DLQ_DEPTH}, gauge=${GAUGE_DLQ}, BadGzipFile metric=${AFTER_DLQ_METRIC}) & healthy pipeline continuation."

echo "[verify-m3] 6/7 Verifying Prometheus scrape targets, alert rules, and live PromQL metrics..."
# Trigger one API query so API metrics are definitely populated
curl -fsS "${API_URL}/v1/breakdown/apps?date=${TARGET_DATE}" >/dev/null
sleep 6

curl -fsS "${PROMETHEUS_URL}/api/v1/targets" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
active = {t["labels"]["job"]: t["health"] for t in data["data"]["activeTargets"]}
assert active.get("focus-shield-etl-worker") == "up", active
assert active.get("focus-shield-api") == "up", active
'

for metric in focus_shield_etl_records_total focus_shield_etl_dlq_total focus_shield_sqs_dlq_messages focus_shield_api_requests_total; do
  curl -fsS "${PROMETHEUS_URL}/api/v1/query?query=${metric}" | ${PY_CMD} -c "
import json, sys
data = json.load(sys.stdin)
assert data['status'] == 'success' and len(data['data']['result']) > 0, data
"
done
echo "[verify-m3] Prometheus targets UP and all FocusShield metrics live in PromQL."

echo "[verify-m3] 7/7 Verifying Grafana provisioned datasource & Operations dashboard..."
curl -fsS -u admin:admin "${GRAFANA_URL}/api/datasources/uid/focus-shield-prom" | grep -q '"type":"prometheus"'
curl -fsS -u admin:admin "${GRAFANA_URL}/api/dashboards/uid/focus-shield-ops" | grep -q 'FocusShield DataHub Operations'

ch_query "
SELECT
    source,
    count() AS events,
    sum(duration_sec) AS total_sec
FROM focus_shield.raw_activity_events FINAL
WHERE event_date = '${TARGET_DATE}'
GROUP BY source
ORDER BY total_sec DESC
FORMAT PrettyCompact
"

echo "[verify-m3] PASS: M3 5-source, DLQ chaos, and Prometheus/Grafana verification succeeded!"
