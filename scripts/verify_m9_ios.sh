#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

API_URL="${API_URL:-http://localhost:${API_PORT:-8000}}"
INGEST_API_KEY="${INGEST_API_KEY:-focus-shield-ingest-dev-key}"
CLICKHOUSE_URL="http://${CLICKHOUSE_HOST:-localhost}:${CLICKHOUSE_PORT:-8123}"
CLICKHOUSE_USER="${CLICKHOUSE_USER:-focus_shield}"
CLICKHOUSE_PASSWORD="${CLICKHOUSE_PASSWORD:-focus_shield}"

if [ -x ".venv/bin/python" ]; then
  PY_CMD=".venv/bin/python"
else
  PY_CMD="python3"
fi

echo "[verify-m9] 1/5 Checking live local stack readiness (API, ClickHouse)..."
curl -fsS "${API_URL}/ready" >/dev/null
curl -fsS "${CLICKHOUSE_URL}/ping" >/dev/null
echo "[verify-m9] Core local services are healthy."

echo "[verify-m9] 2/5 Generating synthetic CoreDuet knowledgeC.db & running ios-check + ios-sync..."
"$PY_CMD" - "${API_URL}" "${INGEST_API_KEY}" <<'PY'
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from focus_shield_collector.config import CollectorConfig, TransportMode, write_config
from focus_shield_collector.ios_knowledge import utc_to_cocoa

api_url, ingest_key = sys.argv[1:3]
raw_ios_uuid = f"M9E2E-{int(time.time()):X}-ABCD-1234"
expected_dev_id = "iphone-" + "".join(ch for ch in raw_ios_uuid.lower() if ch.isalnum())[:12]

with tempfile.TemporaryDirectory(prefix="focus-shield-m9-") as tmpdir:
    tmp = Path(tmpdir)
    db_path = tmp / "knowledgeC.db"
    cfg_path = tmp / "config.toml"
    spool_path = tmp / "spool.db"

    now = datetime.now(tz=UTC).replace(microsecond=0)
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.executescript(
            """
            CREATE TABLE ZSOURCE (Z_PK INTEGER PRIMARY KEY, ZDEVICEID TEXT);
            CREATE TABLE ZSYNCPEER (Z_PK INTEGER PRIMARY KEY, ZDEVICEID TEXT, ZMODEL TEXT);
            CREATE TABLE ZSTRUCTUREDMETADATA (
                Z_PK INTEGER PRIMARY KEY,
                Z_DKDIGITALHEALTHMETADATAKEY__WEBDOMAIN TEXT
            );
            CREATE TABLE ZOBJECT (
                Z_PK INTEGER PRIMARY KEY,
                ZSTREAMNAME TEXT,
                ZVALUESTRING TEXT,
                ZSTARTDATE REAL,
                ZENDDATE REAL,
                ZSOURCE INTEGER,
                ZSTRUCTUREDMETADATA INTEGER
            );
            """
        )
        conn.execute("INSERT INTO ZSOURCE (Z_PK, ZDEVICEID) VALUES (1, NULL)")
        conn.execute("INSERT INTO ZSOURCE (Z_PK, ZDEVICEID) VALUES (2, ?)", (raw_ios_uuid,))
        conn.execute(
            "INSERT INTO ZSYNCPEER (Z_PK, ZDEVICEID, ZMODEL) VALUES (1, ?, 'iPhone16,2')",
            (raw_ios_uuid,),
        )
        conn.execute(
            "INSERT INTO ZSTRUCTUREDMETADATA VALUES "
            "(10, 'https://www.threads.com/@user/post/999?token=secret')"
        )
        conn.execute(
            "INSERT INTO ZSTRUCTUREDMETADATA VALUES "
            "(11, 'https://accounts.google.com/signin')"
        )

        rows = [
            # Local Mac row (MUST be skipped)
            (1, "/app/usage", "com.microsoft.VSCode", utc_to_cocoa(now - timedelta(minutes=25)), utc_to_cocoa(now - timedelta(minutes=20)), 1, None),
            # 12m Threads + 12m Instagram = 24m Social -> triggers live doomscrolling_streak (>=20m)
            (2, "/app/usage", "com.burbn.barcelona", utc_to_cocoa(now - timedelta(minutes=24)), utc_to_cocoa(now - timedelta(minutes=12)), 2, None),
            (3, "/app/usage", "com.burbn.instagram", utc_to_cocoa(now - timedelta(minutes=12)), utc_to_cocoa(now - timedelta(minutes=1)), 2, None),
            # 1Password on iOS -> MUST be dropped
            (4, "/app/usage", "com.agilebits.onepassword-ios", utc_to_cocoa(now - timedelta(minutes=2)), utc_to_cocoa(now - timedelta(minutes=1)), 2, None),
            # Safari webUsage -> domain-only 'threads.com'
            (5, "/app/webUsage", "com.apple.mobilesafari", utc_to_cocoa(now - timedelta(minutes=1)), utc_to_cocoa(now - timedelta(seconds=10)), 2, 10),
            # Denied domain -> MUST be dropped
            (6, "/app/webUsage", "com.apple.mobilesafari", utc_to_cocoa(now - timedelta(minutes=1)), utc_to_cocoa(now - timedelta(seconds=20)), 2, 11),
        ]
        conn.executemany(
            """
            INSERT INTO ZOBJECT (
                Z_PK, ZSTREAMNAME, ZVALUESTRING, ZSTARTDATE, ZENDDATE,
                ZSOURCE, ZSTRUCTUREDMETADATA
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    conn.close()

    write_config(
        CollectorConfig(
            device_id="macos-m9-host",
            spool_path=str(spool_path),
            transport_mode=TransportMode.HTTP,
            ingest_url=f"{api_url}/v1/ingest/events",
            ingest_api_key=ingest_key,
            enable_ios_screentime=True,
            ios_knowledge_db_path=str(db_path),
        ),
        cfg_path,
    )

    cli = [sys.executable, "-m", "focus_shield_collector.cli"]

    check_proc = subprocess.run(
        [*cli, "ios-check", "--config", str(cfg_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    diag = json.loads(check_proc.stdout)
    assert diag["readable"] is True and diag["local_mac_rows_skipped"] == 1, diag
    assert len(diag["remote_devices"]) == 1 and diag["remote_devices"][0]["device_id"] == expected_dev_id, diag

    sync_proc = subprocess.run(
        [*cli, "ios-sync", "--config", str(cfg_path), "--flush"],
        capture_output=True,
        text=True,
        check=True,
    )
    # Extract the final JSON object from stdout (structlog emits JSON lines before CLI summary).
    summary = json.loads(sync_proc.stdout[sync_proc.stdout.rfind("\n{") + 1 :])
    assert summary["status"] == "ok" and summary["enqueued"] == 3 and summary["flushed_count"] == 3, summary

    # Second run is incremental no-op (watermark skips already synced rows).
    sync2_proc = subprocess.run(
        [*cli, "ios-sync", "--config", str(cfg_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    summary2 = json.loads(sync2_proc.stdout[sync2_proc.stdout.rfind("\n{") + 1 :])
    assert summary2["rows_scanned"] == 0 and summary2["enqueued"] == 0, summary2

    Path("/tmp/focus-shield-m9-device-id").write_text(expected_dev_id, encoding="utf-8")
    print(f"IOS_SYNC_OK device_id={expected_dev_id} flushed={summary['flushed_count']}")
PY

DEVICE_ID="$(cat /tmp/focus-shield-m9-device-id)"
rm -f /tmp/focus-shield-m9-device-id

echo "[verify-m9] 3/5 Verifying live doomscrolling_streak alert persisted in PostgreSQL for ${DEVICE_ID}..."
ALERT_FOUND=0
for _ in $(seq 1 20); do
  ALERT_FOUND=$(curl -fsS "${API_URL}/v1/alerts?device_id=${DEVICE_ID}&rule_id=doomscrolling_streak&limit=10" | "$PY_CMD" -c '
import json, sys
print(len(json.load(sys.stdin).get("items", [])))
')
  if [ "${ALERT_FOUND}" -ge 1 ]; then
    break
  fi
  sleep 1
done
if [ "${ALERT_FOUND}" -lt 1 ]; then
  echo "[verify-m9] FAIL: Expected live doomscrolling_streak alert for ${DEVICE_ID}." >&2
  exit 1
fi
echo "[verify-m9] Verified live doomscrolling_streak alert (${ALERT_FOUND} alert(s))."

echo "[verify-m9] 4/5 Waiting for S3 Cold Archiver -> SQS -> ETL -> ClickHouse rows for ${DEVICE_ID}..."
CH_ROWS=0
for _ in $(seq 1 35); do
  CH_ROWS=$(curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
    --data-binary "SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE device_id = '${DEVICE_ID}' AND source = 'ios-screentime'" \
    "${CLICKHOUSE_URL}/" | tr -d '[:space:]')
  if [ "${CH_ROWS}" -ge 3 ]; then
    break
  fi
  sleep 2
done
if [ "${CH_ROWS}" -lt 3 ]; then
  echo "[verify-m9] FAIL: Expected >= 3 ios-screentime ClickHouse rows for ${DEVICE_ID}, got ${CH_ROWS}." >&2
  exit 1
fi

echo "[verify-m9] 5/5 Verifying Mac exclusion and privacy guarantees in ClickHouse..."
LEAKS=$(curl -fsS -u "${CLICKHOUSE_USER}:${CLICKHOUSE_PASSWORD}" \
  --data-binary "SELECT countIf(app_name IN ('Visual Studio Code', '1Password', 'accounts.google.com') OR position(app_name, 'token=secret') > 0) FROM focus_shield.raw_activity_events FINAL WHERE device_id = '${DEVICE_ID}'" \
  "${CLICKHOUSE_URL}/" | tr -d '[:space:]')
if [ "${LEAKS}" != "0" ]; then
  echo "[verify-m9] FAIL: Found ${LEAKS} privacy/exclusion violating rows in ClickHouse." >&2
  exit 1
fi

echo "[verify-m9] PASS: M9 iOS Screen Time verification succeeded (device_id=${DEVICE_ID}, ch_rows=${CH_ROWS}, live_alerts=${ALERT_FOUND}, privacy_leaks=0)."
