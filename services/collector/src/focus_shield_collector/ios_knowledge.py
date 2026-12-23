from __future__ import annotations

import shutil
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from focus_shield.contracts import RawActivityEvent, split_event_at_utc_midnight
from focus_shield_collector.aggregator import build_deterministic_event_id
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.ios_bundles import (
    DEFAULT_DENIED_IOS_BUNDLES,
    IosBundleResolver,
    resolve_ios_device_identity,
)
from focus_shield_collector.privacy import PrivacyFilter, extract_domain

SOURCE_IOS_SCREENTIME = "ios-screentime"
# Apple Core Data / Cocoa epoch starts 2001-01-01T00:00:00Z (978307200s after Unix epoch).
COCOA_EPOCH_OFFSET_SEC = 978307200
DEFAULT_KNOWLEDGE_DB_PATH = (
    Path.home() / "Library" / "Application Support" / "Knowledge" / "knowledgeC.db"
)
IOS_WATERMARK_STATE_KEY = "ios_knowledge_last_z_pk"


@dataclass(frozen=True)
class DiscoveredIosDevice:
    """Summary of one remote iOS device found inside macOS knowledgeC.db."""

    raw_device_id: str
    device_id: str
    device_name: str
    model: str
    usage_rows: int
    web_rows: int
    earliest_utc: str
    latest_utc: str


@dataclass(frozen=True)
class IosDiagnostics:
    """Pre-flight diagnostic report returned by `focus-shield-collector ios-check`."""

    db_path: str
    exists: bool
    readable: bool
    error: str
    local_mac_rows_skipped: int
    remote_devices: list[DiscoveredIosDevice]
    sample_top_apps: list[dict[str, Any]]


@dataclass(frozen=True)
class IosSyncResult:
    """Result of one incremental or backfill read from knowledgeC.db."""

    events: list[RawActivityEvent]
    max_pk: int
    rows_scanned: int
    rows_dropped: int
    devices_seen: list[str]


def cocoa_to_utc(cocoa_seconds: float) -> datetime:
    """Convert Apple Core Data epoch seconds (since 2001-01-01Z) to UTC datetime."""
    return datetime.fromtimestamp(cocoa_seconds + COCOA_EPOCH_OFFSET_SEC, tz=UTC)


def utc_to_cocoa(dt: datetime) -> float:
    """Convert timezone-aware UTC datetime to Apple Core Data epoch seconds."""
    return dt.astimezone(UTC).timestamp() - COCOA_EPOCH_OFFSET_SEC


@contextmanager
def open_readonly_knowledge_snapshot(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Copy knowledgeC.db (+WAL/SHM) to a temp dir and open read-only.

    Avoids SQLITE_BUSY lock contention and guarantees Apple's live CoreDuet
    database is never mutated.
    """
    if not db_path.exists():
        raise FileNotFoundError(
            f"knowledgeC.db not found at {db_path}. "
            "Enable Screen Time -> Share Across Devices on macOS and iPhone."
        )

    with tempfile.TemporaryDirectory(prefix="focus-shield-knowledge-") as tmpdir:
        tmp_root = Path(tmpdir)
        copied_db = tmp_root / "knowledgeC.db"
        try:
            shutil.copy2(db_path, copied_db)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(f"{db_path}{suffix}")
                if sidecar.exists():
                    shutil.copy2(sidecar, tmp_root / f"knowledgeC.db{suffix}")
        except PermissionError as exc:
            raise PermissionError(
                f"Permission denied reading {db_path}. Grant macOS Full Disk Access "
                "(System Settings -> Privacy & Security -> Full Disk Access) to your "
                "Terminal / Python binary."
            ) from exc

        conn = sqlite3.connect(f"file:{copied_db}?mode=ro", uri=True)
        try:
            yield conn
        finally:
            conn.close()


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    if not _table_exists(conn, table_name):
        return set()
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r[1]) for r in rows}


def _load_device_models(conn: sqlite3.Connection) -> dict[str, str]:
    if not _table_exists(conn, "ZSYNCPEER"):
        return {}
    cols = _table_columns(conn, "ZSYNCPEER")
    if not {"ZDEVICEID", "ZMODEL"}.issubset(cols):
        return {}
    rows = conn.execute(
        "SELECT ZDEVICEID, ZMODEL FROM ZSYNCPEER WHERE ZDEVICEID IS NOT NULL"
    ).fetchall()
    return {str(r[0]): str(r[1] or "") for r in rows}


def lookup_single_syncpeer_ios_model(db_path: Path = DEFAULT_KNOWLEDGE_DB_PATH) -> str:
    """Return the iPhone/iPad ZSYNCPEER.ZMODEL when exactly one iOS peer is registered."""
    if not db_path.exists():
        return ""
    try:
        with open_readonly_knowledge_snapshot(db_path) as conn:
            models = [
                m.strip()
                for m in _load_device_models(conn).values()
                if m.strip().lower().startswith(("iphone", "ipad"))
            ]
            unique = sorted(set(models))
            return unique[0] if len(unique) == 1 else ""
    except (PermissionError, sqlite3.Error, OSError):
        return ""


def inspect_knowledge_db(
    *,
    db_path: Path = DEFAULT_KNOWLEDGE_DB_PATH,
    categorizer: ActivityCategorizer | None = None,
    device_name_overrides: dict[str, str] | None = None,
    bundle_overrides: dict[str, dict[str, str]] | None = None,
) -> IosDiagnostics:
    """Inspect macOS knowledgeC.db and report readability and synced iOS devices."""
    if not db_path.exists():
        return IosDiagnostics(
            db_path=str(db_path),
            exists=False,
            readable=False,
            error=(
                f"knowledgeC.db not found at {db_path}. Ensure Screen Time and "
                "Share Across Devices are enabled."
            ),
            local_mac_rows_skipped=0,
            remote_devices=[],
            sample_top_apps=[],
        )

    try:
        with open_readonly_knowledge_snapshot(db_path) as conn:
            if not _table_exists(conn, "ZOBJECT") or not _table_exists(conn, "ZSOURCE"):
                return IosDiagnostics(
                    db_path=str(db_path),
                    exists=True,
                    readable=True,
                    error="Missing ZOBJECT/ZSOURCE CoreDuet tables in database.",
                    local_mac_rows_skipped=0,
                    remote_devices=[],
                    sample_top_apps=[],
                )

            local_row = conn.execute(
                """
                SELECT COUNT(*)
                FROM ZOBJECT o
                LEFT JOIN ZSOURCE s ON o.ZSOURCE = s.Z_PK
                WHERE o.ZSTREAMNAME IN ('/app/usage', '/app/webUsage')
                  AND (s.ZDEVICEID IS NULL OR TRIM(s.ZDEVICEID) = '')
                """
            ).fetchone()
            local_mac_rows = int(local_row[0]) if local_row else 0

            models = _load_device_models(conn)
            dev_rows = conn.execute(
                """
                SELECT
                    s.ZDEVICEID,
                    SUM(CASE WHEN o.ZSTREAMNAME = '/app/usage' THEN 1 ELSE 0 END) AS usage_cnt,
                    SUM(CASE WHEN o.ZSTREAMNAME = '/app/webUsage' THEN 1 ELSE 0 END) AS web_cnt,
                    MIN(o.ZSTARTDATE) AS min_start,
                    MAX(o.ZENDDATE) AS max_end
                FROM ZOBJECT o
                JOIN ZSOURCE s ON o.ZSOURCE = s.Z_PK
                WHERE o.ZSTREAMNAME IN ('/app/usage', '/app/webUsage')
                  AND s.ZDEVICEID IS NOT NULL
                  AND TRIM(s.ZDEVICEID) != ''
                GROUP BY s.ZDEVICEID
                ORDER BY usage_cnt DESC
                """
            ).fetchall()

            devices: list[DiscoveredIosDevice] = []
            for row in dev_rows:
                raw_id = str(row[0])
                model = models.get(raw_id, "")
                dev_id, dev_name = resolve_ios_device_identity(
                    raw_id,
                    model=model,
                    name_overrides=device_name_overrides,
                )
                earliest = cocoa_to_utc(float(row[3])).isoformat() if row[3] is not None else ""
                latest = cocoa_to_utc(float(row[4])).isoformat() if row[4] is not None else ""
                devices.append(
                    DiscoveredIosDevice(
                        raw_device_id=raw_id,
                        device_id=dev_id,
                        device_name=dev_name,
                        model=model,
                        usage_rows=int(row[1] or 0),
                        web_rows=int(row[2] or 0),
                        earliest_utc=earliest,
                        latest_utc=latest,
                    )
                )

            resolver = IosBundleResolver(
                categorizer=categorizer or ActivityCategorizer(),
                bundle_overrides=bundle_overrides,
            )
            top_rows = conn.execute(
                """
                SELECT o.ZVALUESTRING, COUNT(*) AS cnt, SUM(o.ZENDDATE - o.ZSTARTDATE) AS dur
                FROM ZOBJECT o
                JOIN ZSOURCE s ON o.ZSOURCE = s.Z_PK
                WHERE o.ZSTREAMNAME = '/app/usage'
                  AND s.ZDEVICEID IS NOT NULL
                  AND TRIM(s.ZDEVICEID) != ''
                  AND o.ZVALUESTRING IS NOT NULL
                GROUP BY o.ZVALUESTRING
                ORDER BY dur DESC
                LIMIT 10
                """
            ).fetchall()
            sample_top: list[dict[str, Any]] = []
            for row in top_rows:
                bundle = str(row[0])
                app_name, category = resolver.resolve(bundle)
                sample_top.append(
                    {
                        "bundle_id": bundle,
                        "app_name": app_name,
                        "category": category.value,
                        "sessions": int(row[1] or 0),
                        "total_sec": round(float(row[2] or 0.0)),
                    }
                )

            return IosDiagnostics(
                db_path=str(db_path),
                exists=True,
                readable=True,
                error="",
                local_mac_rows_skipped=local_mac_rows,
                remote_devices=devices,
                sample_top_apps=sample_top,
            )
    except (PermissionError, sqlite3.Error, OSError) as exc:
        return IosDiagnostics(
            db_path=str(db_path),
            exists=True,
            readable=False,
            error=str(exc),
            local_mac_rows_skipped=0,
            remote_devices=[],
            sample_top_apps=[],
        )


def read_ios_screentime_events(
    *,
    db_path: Path = DEFAULT_KNOWLEDGE_DB_PATH,
    privacy: PrivacyFilter,
    categorizer: ActivityCategorizer,
    since_pk: int = 0,
    since_days: int | None = None,
    include_web_usage: bool = True,
    min_session_sec: int = 3,
    device_name_overrides: dict[str, str] | None = None,
    bundle_overrides: dict[str, dict[str, str]] | None = None,
    now_utc: datetime | None = None,
) -> IosSyncResult:
    """Read synced iOS Screen Time intervals from macOS knowledgeC.db.

    Strictly filters to remote synced devices (``ZSOURCE.ZDEVICEID IS NOT NULL``)
    so local MacBook usage is never double-counted with ``macos-window``.
    """
    resolver = IosBundleResolver(
        categorizer=categorizer,
        bundle_overrides=bundle_overrides,
    )

    streams = ["'/app/usage'"]
    if include_web_usage:
        streams.append("'/app/webUsage'")
    stream_clause = ", ".join(streams)

    where_clauses = [
        f"o.ZSTREAMNAME IN ({stream_clause})",
        "s.ZDEVICEID IS NOT NULL",
        "TRIM(s.ZDEVICEID) != ''",
        "o.ZSTARTDATE IS NOT NULL",
        "o.ZENDDATE IS NOT NULL",
        "o.ZENDDATE > o.ZSTARTDATE",
    ]
    params: list[Any] = []
    if since_pk > 0:
        where_clauses.append("o.Z_PK > ?")
        params.append(since_pk)
    if since_days is not None and since_days > 0:
        anchor = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
        cutoff = anchor - timedelta(days=since_days)
        where_clauses.append("o.ZSTARTDATE >= ?")
        params.append(utc_to_cocoa(cutoff))

    events: list[RawActivityEvent] = []
    max_pk = since_pk
    rows_scanned = 0
    rows_dropped = 0
    device_counter: Counter[str] = Counter()

    with open_readonly_knowledge_snapshot(db_path) as conn:
        if not _table_exists(conn, "ZOBJECT") or not _table_exists(conn, "ZSOURCE"):
            return IosSyncResult(
                events=[],
                max_pk=since_pk,
                rows_scanned=0,
                rows_dropped=0,
                devices_seen=[],
            )

        models = _load_device_models(conn)
        meta_cols = _table_columns(conn, "ZSTRUCTUREDMETADATA")
        has_web_domain = "Z_DKDIGITALHEALTHMETADATAKEY__WEBDOMAIN" in meta_cols
        web_col_expr = (
            "m.Z_DKDIGITALHEALTHMETADATAKEY__WEBDOMAIN"
            if has_web_domain
            else "NULL"
        )
        meta_join = (
            "LEFT JOIN ZSTRUCTUREDMETADATA m ON o.ZSTRUCTUREDMETADATA = m.Z_PK"
            if meta_cols
            else ""
        )

        query = f"""
            SELECT
                o.Z_PK,
                o.ZSTREAMNAME,
                o.ZVALUESTRING,
                o.ZSTARTDATE,
                o.ZENDDATE,
                s.ZDEVICEID,
                {web_col_expr} AS web_domain
            FROM ZOBJECT o
            JOIN ZSOURCE s ON o.ZSOURCE = s.Z_PK
            {meta_join}
            WHERE {' AND '.join(where_clauses)}
            ORDER BY o.Z_PK ASC
        """
        rows = conn.execute(query, params).fetchall()

        for row in rows:
            rows_scanned += 1
            z_pk = int(row[0])
            if z_pk > max_pk:
                max_pk = z_pk

            stream_name = str(row[1])
            value_str = str(row[2] or "").strip()
            start_utc = cocoa_to_utc(float(row[3]))
            end_utc = cocoa_to_utc(float(row[4]))
            raw_device_id = str(row[5]).strip()
            raw_web_domain = str(row[6] or "").strip()

            duration_sec = round((end_utc - start_utc).total_seconds())
            if duration_sec < min_session_sec or duration_sec > 86400:
                rows_dropped += 1
                continue

            device_id, device_name = resolve_ios_device_identity(
                raw_device_id,
                model=models.get(raw_device_id, ""),
                name_overrides=device_name_overrides,
            )

            if stream_name == "/app/webUsage":
                domain = extract_domain(raw_web_domain or value_str)
                if domain is None or privacy.is_domain_denied(domain):
                    rows_dropped += 1
                    continue
                app_name = domain
                category = categorizer.categorize_domain(domain)
                metadata: dict[str, Any] = {
                    "collector": "ios-knowledgec",
                    "stream": "/app/webUsage",
                    "domain": domain,
                }
            else:
                if not value_str or value_str.lower() in DEFAULT_DENIED_IOS_BUNDLES:
                    rows_dropped += 1
                    continue
                app_name, category = resolver.resolve(value_str)
                if privacy.is_app_denied(app_name) or privacy.is_app_denied(value_str):
                    rows_dropped += 1
                    continue
                metadata = {
                    "collector": "ios-knowledgec",
                    "stream": "/app/usage",
                    "bundle_id": value_str,
                }

            event = RawActivityEvent(
                event_id=build_deterministic_event_id(
                    device_id=device_id,
                    source=SOURCE_IOS_SCREENTIME,
                    app_name=app_name,
                    started_at=start_utc,
                    ended_at=end_utc,
                ),
                source=SOURCE_IOS_SCREENTIME,
                device_id=device_id,
                device_name=device_name,
                app_name=app_name,
                title="",
                category=category,
                started_at=start_utc,
                ended_at=end_utc,
                duration_sec=duration_sec,
                metadata=metadata,
            )
            events.extend(split_event_at_utc_midnight(event))
            device_counter[device_id] += 1

    return IosSyncResult(
        events=events,
        max_pk=max_pk,
        rows_scanned=rows_scanned,
        rows_dropped=rows_dropped,
        devices_seen=sorted(device_counter.keys()),
    )
