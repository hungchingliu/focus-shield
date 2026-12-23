#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

API_URL="${API_URL:-http://localhost:${API_PORT:-8000}}"
INGEST_API_KEY="${INGEST_API_KEY:-focus-shield-ingest-dev-key}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"
AWS_ENDPOINT_URL="${AWS_ENDPOINT_URL:-http://localhost:4566}"
AWS_REGION="${AWS_REGION:-us-east-1}"
S3_BUCKET="${S3_BUCKET:-focus-shield-raw-logs}"

if [ -x ".venv/bin/python" ]; then
  PY_CMD=".venv/bin/python"
else
  PY_CMD="python3"
fi

echo "[verify-m8] 1/5 Checking live local stack readiness (API, ClickHouse, LocalStack)..."
curl -fsS "${API_URL}/ready" >/dev/null
curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
curl -fsS "${AWS_ENDPOINT_URL}/_localstack/health" >/dev/null
echo "[verify-m8] Core local services are healthy."

echo "[verify-m8] 2/5 Running real TCP loopback auth, privacy filtering, and browser-ext -> Hot Path E2E..."
"$PY_CMD" - "${API_URL}" "${INGEST_API_KEY}" "${AWS_ENDPOINT_URL}" "${AWS_REGION}" "${S3_BUCKET}" <<'PY'
import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from focus_shield_collector.config import CollectorConfig, TitleMode, TransportMode
from focus_shield_collector.logging import configure_logging
from focus_shield_collector.runner import CollectorRunner
from focus_shield_collector.sensors import StaticWindowSensor, WindowSample

api_url, ingest_key, aws_endpoint, aws_region, s3_bucket = sys.argv[1:6]
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")

device_id = f"macos-m8-e2e-{int(time.time())}"
logger = configure_logging()

with tempfile.TemporaryDirectory(prefix="focus-shield-m8-") as tmpdir:
    spool_path = str(Path(tmpdir) / "spool.db")
    t_now = datetime.now(tz=UTC).replace(microsecond=0)

    # Phase A: Live Hot Path (loopback browser-ext YouTube binge -> Redpanda doomscrolling alert)
    cfg_hot = CollectorConfig(
        device_id=device_id,
        device_name="MacBook Pro (M8 E2E)",
        local_host="127.0.0.1",
        local_port=47199,
        local_token="m8-e2e-loopback-token-secret",
        spool_path=spool_path,
        title_mode=TitleMode.HASH,
        transport_mode=TransportMode.HTTP,
        ingest_url=f"{api_url}/v1/ingest/events",
        ingest_api_key=ingest_key,
        poll_interval_sec=1.0,
        flush_interval_sec=1.0,
    )
    sensor = StaticWindowSensor(
        [
            WindowSample("Visual Studio Code", "com.microsoft.VSCode", "SecretPlan.md", 0, t_now - timedelta(minutes=25)),
            WindowSample("1Password", "com.1password.1password", "Vault", 0, t_now - timedelta(minutes=23)),
            WindowSample("Slack", "com.tinyspeck.slackmacgap", "alerts", 0, t_now - timedelta(minutes=22)),
        ]
    )
    runner = CollectorRunner(
        config=cfg_hot,
        logger=logger,
        sensor=sensor,
        enable_loopback=True,
    )
    assert runner._loopback is not None
    runner._loopback.start()
    try:
        base = f"http://127.0.0.1:{runner.loopback_port}"
        with httpx.Client(trust_env=False, timeout=10.0) as client:
            health = client.get(f"{base}/health")
            assert health.status_code == 200 and health.json()["status"] == "ok"

            # Unauthenticated loopback POST must return 401.
            unauth = client.post(f"{base}/v1/browser-events", json={"events": []})
            assert unauth.status_code == 401, f"Expected 401, got {unauth.status_code}"

            # 22 minutes of continuous YouTube (22 x 60s chunks) + incognito + denied domain.
            events = []
            for idx in range(22):
                s = t_now - timedelta(minutes=22 - idx)
                e = s + timedelta(seconds=60)
                events.append(
                    {
                        "url": f"https://www.youtube.com/watch?v=private_{idx}",
                        "title": f"Secret Video {idx}",
                        "started_at": s.isoformat(),
                        "ended_at": e.isoformat(),
                        "incognito": False,
                    }
                )
            events.append(
                {
                    "url": "https://reddit.com/r/private",
                    "started_at": (t_now - timedelta(minutes=2)).isoformat(),
                    "ended_at": (t_now - timedelta(minutes=1)).isoformat(),
                    "incognito": True,
                }
            )
            events.append(
                {
                    "url": "https://accounts.google.com/signin",
                    "started_at": (t_now - timedelta(minutes=2)).isoformat(),
                    "ended_at": (t_now - timedelta(minutes=1)).isoformat(),
                    "incognito": False,
                }
            )

            resp = client.post(
                f"{base}/v1/browser-events",
                json={"events": events},
                headers={"Authorization": f"Bearer {cfg_hot.local_token}"},
            )
            assert resp.status_code == 202, resp.text
            body = resp.json()
            assert body == {"accepted": 22, "dropped": 2}, f"Unexpected loopback body: {body}"

        # Poll deterministic macOS sensor samples (VS Code emitted; 1Password dropped) and flush.
        for _ in range(3):
            runner.poll_once()
        final_ev = runner._aggregator.flush()
        if final_ev:
            runner._spool.enqueue(final_ev)

        res = runner.flush_spool_once(ignore_backoff=True)
        assert res is not None and res.transport == "http" and res.delivered_count >= 23, res
        print(f"HOT_PATH_OK device_id={device_id} delivered={res.delivered_count}")
    finally:
        runner._loopback.stop()
        runner._spool.close()

    # Phase B: Offline Cold Path Fallback (unreachable HTTP -> SQLite WAL retention -> S3 PutObject)
    spool_offline = str(Path(tmpdir) / "spool_offline.db")
    cfg_cold = CollectorConfig(
        device_id=device_id,
        device_name="MacBook Pro (M8 E2E)",
        spool_path=spool_offline,
        title_mode=TitleMode.HASH,
        transport_mode=TransportMode.HYBRID,
        ingest_url="http://127.0.0.1:1/v1/ingest/events",
        ingest_api_key=ingest_key,
        s3_bucket=s3_bucket,
        aws_region=aws_region,
        aws_endpoint_url=aws_endpoint,
        s3_fallback_age_sec=300,
    )
    offline_sensor = StaticWindowSensor(
        [
            WindowSample("Terminal", "com.apple.Terminal", "ssh prod", 0, t_now - timedelta(minutes=10)),
            WindowSample("Finder", "com.apple.finder", "", 0, t_now - timedelta(minutes=8)),
        ]
    )
    offline_runner = CollectorRunner(
        config=cfg_cold,
        logger=logger,
        sensor=offline_sensor,
        enable_loopback=False,
    )
    try:
        offline_runner.poll_once()
        offline_runner.poll_once()
        # First flush fails HTTP and retains event safely in SQLite WAL (younger than 300s).
        deferred = offline_runner.flush_spool_once(ignore_backoff=True, force_s3_fallback=False)
        assert deferred is None
        assert offline_runner._spool.stats().pending_count == 1

        # Forced S3 Cold Path fallback uploads .jsonl.gz directly to LocalStack S3 -> SQS -> ETL.
        s3_res = offline_runner.flush_spool_once(ignore_backoff=True, force_s3_fallback=True)
        assert s3_res is not None and s3_res.transport == "s3" and s3_res.delivered_count == 1, s3_res
        assert offline_runner._spool.stats().pending_count == 0
        print(f"COLD_FALLBACK_OK keys={s3_res.details.get('keys')}")
    finally:
        offline_runner._spool.close()

    Path("/tmp/focus-shield-m8-device-id").write_text(device_id, encoding="utf-8")
PY

DEVICE_ID="$(cat /tmp/focus-shield-m8-device-id)"
rm -f /tmp/focus-shield-m8-device-id

echo "[verify-m8] 3/5 Verifying real-time doomscrolling_streak alert persisted in PostgreSQL for ${DEVICE_ID}..."
ALERT_FOUND=0
for _ in $(seq 1 20); do
  ALERT_FOUND=$(curl -fsS "${API_URL}/v1/alerts?device_id=${DEVICE_ID}&rule_id=doomscrolling_streak&limit=10" | "$PY_CMD" -c '
import json, sys
data = json.load(sys.stdin)
print(len(data.get("items", [])))
')
  if [ "${ALERT_FOUND}" -ge 1 ]; then
    break
  fi
  sleep 1
done
if [ "${ALERT_FOUND}" -lt 1 ]; then
  echo "[verify-m8] FAIL: Expected live doomscrolling_streak alert for ${DEVICE_ID}." >&2
  exit 1
fi
echo "[verify-m8] Verified live doomscrolling_streak alert in PostgreSQL (${ALERT_FOUND} alert(s))."

echo "[verify-m8] 4/5 Waiting for Cold Path S3 fallback (macos-window) & Hot->Cold Archiver (browser-ext) in ClickHouse..."
CH_BROWSER=0
CH_MACOS=0
for _ in $(seq 1 35); do
  CH_MACOS=$(curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE device_id = '${DEVICE_ID}' AND source = 'macos-window'" \
    "${CLICKHOUSE_URL}/" | tr -d '[:space:]')
  CH_BROWSER=$(curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE device_id = '${DEVICE_ID}' AND source = 'browser-ext'" \
    "${CLICKHOUSE_URL}/" | tr -d '[:space:]')
  if [ "${CH_MACOS}" -ge 1 ] && [ "${CH_BROWSER}" -ge 22 ]; then
    break
  fi
  sleep 2
done
if [ "${CH_MACOS}" -lt 1 ] || [ "${CH_BROWSER}" -lt 22 ]; then
  echo "[verify-m8] FAIL: Expected ClickHouse rows for ${DEVICE_ID}: macos-window=${CH_MACOS} (>=1), browser-ext=${CH_BROWSER} (>=22)." >&2
  exit 1
fi

echo "[verify-m8] 5/5 Verifying privacy guarantees persisted in ClickHouse (hashed titles, domain-only, zero 1Password/incognito)..."
PRIVACY_CHECK=$(curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
  --data-binary "SELECT countIf(app_name = '1Password' OR app_name = 'reddit.com' OR app_name = 'accounts.google.com' OR position(title, 'Secret') > 0 OR position(app_name, 'watch?v=') > 0) FROM focus_shield.raw_activity_events FINAL WHERE device_id = '${DEVICE_ID}'" \
  "${CLICKHOUSE_URL}/" | tr -d '[:space:]')
if [ "${PRIVACY_CHECK}" != "0" ]; then
  echo "[verify-m8] FAIL: Privacy leakage detected in ClickHouse (${PRIVACY_CHECK} violating rows)." >&2
  exit 1
fi

echo "[verify-m8] PASS: M8 real-collector verification succeeded (device_id=${DEVICE_ID}, macos-window=${CH_MACOS}, browser-ext=${CH_BROWSER}, live_alerts=${ALERT_FOUND}, privacy_leaks=0)."
