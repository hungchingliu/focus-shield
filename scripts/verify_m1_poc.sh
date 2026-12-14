#!/usr/bin/env bash
set -euo pipefail

LOCALSTACK_URL="${AWS_ENDPOINT_URL:-http://localhost:4566}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"
METRICS_URL="http://localhost:${ETL_METRICS_PORT:-9101}/metrics"

RUN_DATE="2026-12-14"
EVENT_COUNT=20
EXPECTED_SPLIT_ROWS=21
BATCH_ID="m1-smoke-$(date -u +%Y%m%dT%H%M%SZ)"

if [ -x ".venv/bin/focus-shield-generate" ]; then
  GEN_CMD=".venv/bin/focus-shield-generate"
else
  GEN_CMD="uv run focus-shield-generate"
fi

ch_query() {
  curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "$1" \
    "${CLICKHOUSE_URL}/"
}

get_success_batches() {
  curl -fsS "${METRICS_URL}" | awk '
    /^focus_shield_etl_batches_total\{.*source="ios-screentime-mock".*status="success".*\}/ {
      print int($2)
      found = 1
    }
    END { if (!found) print 0 }
  '
}

echo "[verify-m1] 1/5 Checking LocalStack, ClickHouse, and ETL Worker health..."
curl -fsS "${LOCALSTACK_URL}/_localstack/health" >/dev/null
curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
curl -fsS "${METRICS_URL}" >/dev/null
echo "[verify-m1] All services healthy."

BEFORE_BATCHES=$(get_success_batches)

echo "[verify-m1] 2/5 Generating & uploading batch '${BATCH_ID}' (count=${EVENT_COUNT}, profile=midnight_crossover)..."
${GEN_CMD} \
  --date "${RUN_DATE}" \
  --count "${EVENT_COUNT}" \
  --profile midnight_crossover \
  --seed 42 \
  --batch-id "${BATCH_ID}"

echo "[verify-m1] 3/5 Waiting for ClickHouse ingestion (expecting ${EXPECTED_SPLIT_ROWS} rows after UTC midnight split)..."
ACTUAL_ROWS=0
for _ in $(seq 1 30); do
  ACTUAL_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${BATCH_ID}'" | tr -d '[:space:]')
  if [ "${ACTUAL_ROWS}" -eq "${EXPECTED_SPLIT_ROWS}" ]; then
    break
  fi
  sleep 1
done

if [ "${ACTUAL_ROWS}" -ne "${EXPECTED_SPLIT_ROWS}" ]; then
  echo "[verify-m1] FAIL: Expected ${EXPECTED_SPLIT_ROWS} rows in ClickHouse, got ${ACTUAL_ROWS}" >&2
  exit 1
fi

DAY_14_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${BATCH_ID}' AND event_date = '2026-12-14'" | tr -d '[:space:]')
DAY_15_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${BATCH_ID}' AND event_date = '2026-12-15'" | tr -d '[:space:]')
if [ "${DAY_14_ROWS}" -ne 20 ] || [ "${DAY_15_ROWS}" -ne 1 ]; then
  echo "[verify-m1] FAIL: Expected midnight split 20 rows on 2026-12-14 and 1 row on 2026-12-15, got ${DAY_14_ROWS} and ${DAY_15_ROWS}" >&2
  exit 1
fi
echo "[verify-m1] Verified ${ACTUAL_ROWS} rows ingested (20 on 2026-12-14 + 1 midnight spillover on 2026-12-15)."

echo "[verify-m1] 4/5 Re-uploading identical batch to verify ReplacingMergeTree idempotency..."
AFTER_FIRST_BATCHES=$(get_success_batches)
${GEN_CMD} \
  --date "${RUN_DATE}" \
  --count "${EVENT_COUNT}" \
  --profile midnight_crossover \
  --seed 42 \
  --batch-id "${BATCH_ID}"

AFTER_SECOND_BATCHES="${AFTER_FIRST_BATCHES}"
for _ in $(seq 1 30); do
  AFTER_SECOND_BATCHES=$(get_success_batches)
  if [ "${AFTER_SECOND_BATCHES}" -gt "${AFTER_FIRST_BATCHES}" ]; then
    break
  fi
  sleep 1
done

if [ "${AFTER_SECOND_BATCHES}" -le "${AFTER_FIRST_BATCHES}" ]; then
  echo "[verify-m1] FAIL: Duplicate batch was not processed by ETL worker within timeout" >&2
  exit 1
fi

DEDUP_ROWS=$(ch_query "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id = '${BATCH_ID}'" | tr -d '[:space:]')
if [ "${DEDUP_ROWS}" -ne "${EXPECTED_SPLIT_ROWS}" ]; then
  echo "[verify-m1] FAIL: Expected ${EXPECTED_SPLIT_ROWS} deduplicated rows after duplicate upload, got ${DEDUP_ROWS}" >&2
  exit 1
fi
echo "[verify-m1] Verified idempotency: FINAL row count stayed ${DEDUP_ROWS} after duplicate batch upload (batches: ${BEFORE_BATCHES} -> ${AFTER_SECOND_BATCHES})."

echo "[verify-m1] 5/5 Checking Prometheus metrics & ClickHouse sample..."
METRICS_BODY=$(curl -fsS "${METRICS_URL}")
echo "${METRICS_BODY}" | grep -q 'focus_shield_etl_batches_total{'
echo "${METRICS_BODY}" | grep -q 'focus_shield_etl_records_total{'

ch_query "
SELECT
    event_date,
    app_name,
    category,
    count() AS sessions,
    sum(duration_sec) AS total_sec
FROM focus_shield.raw_activity_events FINAL
WHERE batch_id = '${BATCH_ID}'
GROUP BY event_date, app_name, category
ORDER BY event_date, total_sec DESC
FORMAT PrettyCompact
"

echo "[verify-m1] PASS: M1 E2E POC verification succeeded!"
