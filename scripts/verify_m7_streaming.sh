#!/usr/bin/env bash
set -euo pipefail

MODE="${MODE:-local}"
WEB_UI_URL="${WEB_UI_URL:-http://localhost:${WEB_UI_PORT:-3000}}"
API_URL="${API_URL:-http://localhost:${API_PORT:-8000}}"
INGEST_API_KEY="${INGEST_API_KEY:-focus-shield-ingest-dev-key}"
STREAM_METRICS_URL="${STREAM_METRICS_URL:-http://localhost:${STREAM_METRICS_PORT:-9102}/metrics}"
PROMETHEUS_URL="${PROMETHEUS_URL:-http://localhost:${PROMETHEUS_PORT:-9090}}"
GRAFANA_URL="${GRAFANA_URL:-http://localhost:${GRAFANA_PORT:-3001}}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"
KAFKA_BOOTSTRAP_SERVERS="${KAFKA_BOOTSTRAP_SERVERS:-localhost:19092}"

if [ -x ".venv/bin/focus-shield-stream-sim" ]; then
  SIM_CMD=".venv/bin/focus-shield-stream-sim"
else
  SIM_CMD="uv run focus-shield-stream-sim"
fi

if [ -x ".venv/bin/python" ]; then
  PY_CMD=".venv/bin/python"
else
  PY_CMD="python3"
fi

get_stream_metric() {
  local pattern="$1"
  curl -fsS "${STREAM_METRICS_URL}" | awk -v pat="${pattern}" '
    $0 ~ pat { sum += $2; found = 1 }
    END { if (!found) print 0; else printf "%.0f\n", sum }
  '
}

echo "[verify-m7] 1/6 Checking Hot Path service health (MODE=${MODE})..."
curl -fsS "${API_URL}/ready" >/dev/null
curl -fsS "${WEB_UI_URL}/" >/dev/null
curl -fsS "${GRAFANA_URL}/api/health" >/dev/null
if [ "${MODE}" = "local" ]; then
  curl -fsS "${STREAM_METRICS_URL}" >/dev/null
  curl -fsS "${PROMETHEUS_URL}/-/ready" >/dev/null
  curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
fi
echo "[verify-m7] Core services are healthy."

echo "[verify-m7] 2/6 Verifying read-only App Plane (403 on Nginx /v1/ingest) and X-API-Key auth (401)..."
APP_PLANE_STATUS=$(curl -s -o /dev/null -w "%{http_code}" -X POST "${WEB_UI_URL}/v1/ingest/events" \
  -H "Content-Type: application/json" \
  -d '{"events":[]}')
if [ "${APP_PLANE_STATUS}" != "403" ]; then
  echo "[verify-m7] FAIL: Expected HTTP 403 on App Plane POST ${WEB_UI_URL}/v1/ingest/events, got ${APP_PLANE_STATUS}" >&2
  exit 1
fi

UNAUTH_STATUS=$(curl -s -o /dev/null -w "%{http_code}" -X POST "${API_URL}/v1/ingest/events" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: wrong-key" \
  -d '{"events":[{"bad":true}]}')
if [ "${UNAUTH_STATUS}" != "401" ]; then
  echo "[verify-m7] FAIL: Expected HTTP 401 for invalid X-API-Key, got ${UNAUTH_STATUS}" >&2
  exit 1
fi
echo "[verify-m7] Verified App Plane read-only enforcement (HTTP 403) & ingest auth (HTTP 401)."

echo "[verify-m7] 3/6 Firing live Hot Path burst (16 events) and verifying SSE push + Postgres focus_alerts..."
BEFORE_FLUSHES=0
if [ "${MODE}" = "local" ]; then
  BEFORE_FLUSHES=$(get_stream_metric '^focus_shield_stream_s3_flushes_total\{.*status="success".*\}')
fi

SSE_OUT="$(mktemp /tmp/focus-shield-sse.XXXXXX)"
SSE_PID=""
cleanup() {
  if [ -n "${SSE_PID}" ]; then
    kill "${SSE_PID}" 2>/dev/null || true
    wait "${SSE_PID}" 2>/dev/null || true
  fi
  rm -f "${SSE_OUT}"
}
trap cleanup EXIT

curl -sS -N --max-time 15 "${WEB_UI_URL}/v1/stream/alerts" >"${SSE_OUT}" 2>/dev/null &
SSE_PID=$!
sleep 2

INGEST_API_KEY="${INGEST_API_KEY}" \
${SIM_CMD} --scenario all --target api --api-url "${API_URL}" >/dev/null

SSE_EVENTS=0
for _ in $(seq 1 15); do
  SSE_EVENTS=$(grep -c '^event: alert$' "${SSE_OUT}" 2>/dev/null || true)
  if [ "${SSE_EVENTS}" -ge 1 ]; then
    break
  fi
  sleep 1
done

kill "${SSE_PID}" 2>/dev/null || true
wait "${SSE_PID}" 2>/dev/null || true
SSE_PID=""

if [ "${SSE_EVENTS}" -lt 1 ]; then
  echo "[verify-m7] FAIL: Expected >= 1 live SSE alert frame from ${WEB_UI_URL}/v1/stream/alerts, got ${SSE_EVENTS}" >&2
  cat "${SSE_OUT}" >&2
  exit 1
fi

ALERTS_JSON=$(curl -fsS "${WEB_UI_URL}/v1/alerts?limit=20")
${PY_CMD} - "${ALERTS_JSON}" <<'PY'
import json, sys

data = json.loads(sys.argv[1])
rules = {item["rule_id"] for item in data.get("items", [])}
expected = {"doomscrolling_streak", "ping_burst", "late_night_guard"}
missing = expected - rules
assert not missing, f"Missing expected persisted alert rules: {sorted(missing)} (found {sorted(rules)})"
print(f"[verify-m7] Verified persisted Postgres focus_alerts covering all 3 rules ({data['total']} total).")
PY
echo "[verify-m7] Verified live SSE delivery (${SSE_EVENTS} live alert frame(s) received over App Plane)."

if [ "${MODE}" != "local" ]; then
  echo "[verify-m7] 4/6-6/6 Skipping direct Kafka/Prometheus port checks in MODE=${MODE} (check Grafana at ${GRAFANA_URL})."
  echo "[verify-m7] PASS: M7 AWS SSM tunnel Hot Path verification succeeded!"
  exit 0
fi

echo "[verify-m7] 4/6 Verifying Kafka DLQ isolation (poison_pill -> focus_shield.events.dlq)..."
BEFORE_DLQ=$(get_stream_metric '^focus_shield_stream_dlq_total\{.*\}')
${SIM_CMD} --scenario poison_pill --target kafka --bootstrap-servers "${KAFKA_BOOTSTRAP_SERVERS}" >/dev/null

AFTER_DLQ="${BEFORE_DLQ}"
for _ in $(seq 1 20); do
  AFTER_DLQ=$(get_stream_metric '^focus_shield_stream_dlq_total\{.*\}')
  if [ "${AFTER_DLQ}" -gt "${BEFORE_DLQ}" ]; then
    break
  fi
  sleep 1
done
if [ "${AFTER_DLQ}" -le "${BEFORE_DLQ}" ]; then
  echo "[verify-m7] FAIL: Expected focus_shield_stream_dlq_total to increment (${BEFORE_DLQ}->${AFTER_DLQ})" >&2
  exit 1
fi
echo "[verify-m7] Verified Kafka DLQ isolation (focus_shield_stream_dlq_total: ${BEFORE_DLQ}->${AFTER_DLQ})."

echo "[verify-m7] 5/6 Verifying Kappa-Lite S3 Cold Archiver flush -> SQS -> ETL -> ClickHouse..."
AFTER_FLUSHES="${BEFORE_FLUSHES}"
for _ in $(seq 1 40); do
  AFTER_FLUSHES=$(get_stream_metric '^focus_shield_stream_s3_flushes_total\{.*status="success".*\}')
  if [ "${AFTER_FLUSHES}" -gt "${BEFORE_FLUSHES}" ]; then
    break
  fi
  sleep 1
done
if [ "${AFTER_FLUSHES}" -le "${BEFORE_FLUSHES}" ]; then
  echo "[verify-m7] FAIL: S3 Cold Archiver did not flush within timeout (${BEFORE_FLUSHES}->${AFTER_FLUSHES})" >&2
  exit 1
fi

CH_STREAM_ROWS=0
for _ in $(seq 1 30); do
  CH_STREAM_ROWS=$(curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE batch_id LIKE 'stream-%'" \
    "${CLICKHOUSE_URL}/" | tr -d '[:space:]')
  if [ "${CH_STREAM_ROWS}" -ge 16 ]; then
    break
  fi
  sleep 1
done
if [ "${CH_STREAM_ROWS}" -lt 16 ]; then
  echo "[verify-m7] FAIL: Expected >= 16 stream-archived rows in ClickHouse, got ${CH_STREAM_ROWS}" >&2
  exit 1
fi
echo "[verify-m7] Verified Kappa-Lite bridge (S3 flushes: ${BEFORE_FLUSHES}->${AFTER_FLUSHES}, ClickHouse stream-* rows: ${CH_STREAM_ROWS})."

echo "[verify-m7] 6/6 Verifying Prometheus scrape target and Hot Path metrics..."
sleep 6
curl -fsS "${PROMETHEUS_URL}/api/v1/targets" | ${PY_CMD} -c '
import json, sys
data = json.load(sys.stdin)
active = {t["labels"]["job"]: t["health"] for t in data["data"]["activeTargets"]}
assert active.get("focus-shield-stream-worker") == "up", active
'
for metric in focus_shield_stream_events_consumed_total focus_shield_stream_alerts_fired_total focus_shield_stream_dlq_total focus_shield_stream_s3_flushes_total; do
  curl -fsS "${PROMETHEUS_URL}/api/v1/query?query=${metric}" | ${PY_CMD} -c "
import json, sys
data = json.load(sys.stdin)
assert data['status'] == 'success' and len(data['data']['result']) > 0, data
"
done
echo "[verify-m7] Prometheus focus-shield-stream-worker target UP and all Hot Path metrics live."

echo "[verify-m7] PASS: M7 Redpanda Kappa-Lite streaming, SSE, DLQ, S3 bridge, and Prometheus verification succeeded!"
