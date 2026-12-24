from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from focus_shield.contracts import ActivityCategory
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import CollectorConfig, TitleMode
from focus_shield_collector.ios_bundles import (
    IosBundleResolver,
    humanize_bundle_id,
    resolve_ios_device_identity,
)
from focus_shield_collector.ios_knowledge import (
    SOURCE_IOS_SCREENTIME,
    cocoa_to_utc,
    inspect_knowledge_db,
    read_ios_screentime_events,
    utc_to_cocoa,
)
from focus_shield_collector.logging import configure_logging
from focus_shield_collector.privacy import PrivacyFilter
from focus_shield_collector.runner import CollectorRunner
from focus_shield_collector.sensors import StaticWindowSensor
from focus_shield_collector.spool import SpooledEvent
from focus_shield_collector.transport import DeliveryResult


def _create_synthetic_knowledge_db(db_path: Path, anchor_utc: datetime) -> None:
    """Create a realistic CoreDuet knowledgeC.db with Mac + synced iPhone records."""
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.executescript(
            """
            CREATE TABLE ZSOURCE (
                Z_PK INTEGER PRIMARY KEY,
                ZDEVICEID TEXT
            );
            CREATE TABLE ZSYNCPEER (
                Z_PK INTEGER PRIMARY KEY,
                ZDEVICEID TEXT,
                ZMODEL TEXT
            );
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
        # Source 1 = local Mac (ZDEVICEID IS NULL); Source 2 = synced iPhone 15 Pro Max
        conn.execute("INSERT INTO ZSOURCE (Z_PK, ZDEVICEID) VALUES (1, NULL)")
        conn.execute(
            "INSERT INTO ZSOURCE (Z_PK, ZDEVICEID) VALUES "
            "(2, 'A1B2C3D4-E5F6-7890-ABCD-1234567890EF')"
        )
        conn.execute(
            "INSERT INTO ZSYNCPEER (Z_PK, ZDEVICEID, ZMODEL) VALUES "
            "(1, 'A1B2C3D4-E5F6-7890-ABCD-1234567890EF', 'iPhone16,2')"
        )
        conn.execute(
            "INSERT INTO ZSTRUCTUREDMETADATA (Z_PK, Z_DKDIGITALHEALTHMETADATAKEY__WEBDOMAIN) "
            "VALUES (10, 'https://www.threads.com/@someone/post/123?secret=1')"
        )
        conn.execute(
            "INSERT INTO ZSTRUCTUREDMETADATA (Z_PK, Z_DKDIGITALHEALTHMETADATAKEY__WEBDOMAIN) "
            "VALUES (11, 'https://accounts.google.com/signin')"
        )

        rows = [
            # Local Mac row -> MUST be excluded to avoid double-counting with macos-window
            (
                1,
                "/app/usage",
                "com.microsoft.VSCode",
                utc_to_cocoa(anchor_utc - timedelta(minutes=50)),
                utc_to_cocoa(anchor_utc - timedelta(minutes=30)),
                1,
                None,
            ),
            # Synced iPhone Threads (Social)
            (
                2,
                "/app/usage",
                "com.burbn.barcelona",
                utc_to_cocoa(anchor_utc - timedelta(minutes=40)),
                utc_to_cocoa(anchor_utc - timedelta(minutes=30)),
                2,
                None,
            ),
            # Synced iPhone Instagram (Social)
            (
                3,
                "/app/usage",
                "com.burbn.instagram",
                utc_to_cocoa(anchor_utc - timedelta(minutes=30)),
                utc_to_cocoa(anchor_utc - timedelta(minutes=20)),
                2,
                None,
            ),
            # Synced iPhone 1Password -> MUST be dropped by sensitive bundle filter
            (
                4,
                "/app/usage",
                "com.agilebits.onepassword-ios",
                utc_to_cocoa(anchor_utc - timedelta(minutes=18)),
                utc_to_cocoa(anchor_utc - timedelta(minutes=16)),
                2,
                None,
            ),
            # Synced iPhone Safari webUsage -> stripped to domain-only 'threads.com'
            (
                5,
                "/app/webUsage",
                "com.apple.mobilesafari",
                utc_to_cocoa(anchor_utc - timedelta(minutes=15)),
                utc_to_cocoa(anchor_utc - timedelta(minutes=10)),
                2,
                10,
            ),
            # Synced iPhone Safari denied domain -> MUST be dropped
            (
                6,
                "/app/webUsage",
                "com.apple.mobilesafari",
                utc_to_cocoa(anchor_utc - timedelta(minutes=9)),
                utc_to_cocoa(anchor_utc - timedelta(minutes=8)),
                2,
                11,
            ),
            # Synced iPhone midnight UTC crossover session (23:55Z -> 00:05Z next day)
            (
                7,
                "/app/usage",
                "com.google.ios.youtube",
                utc_to_cocoa(datetime(2026, 12, 22, 23, 55, 0, tzinfo=UTC)),
                utc_to_cocoa(datetime(2026, 12, 23, 0, 5, 0, tzinfo=UTC)),
                2,
                None,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO ZOBJECT (
                Z_PK, ZSTREAMNAME, ZVALUESTRING, ZSTARTDATE, ZENDDATE,
                ZSOURCE, ZSTRUCTUREDMETADATA
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    conn.close()


class _FakeTransport:
    def __init__(self) -> None:
        self.delivered: list[SpooledEvent] = []

    def deliver(self, events: list[SpooledEvent]) -> DeliveryResult:
        self.delivered.extend(events)
        return DeliveryResult(transport="fake", delivered_count=len(events), details={})


def test_ios_bundle_and_device_identity_resolution() -> None:
    resolver = IosBundleResolver(
        categorizer=ActivityCategorizer(),
        bundle_overrides={"com.custom.reader": {"app_name": "MyReader", "category": "Reading"}},
    )
    assert resolver.resolve("com.burbn.barcelona") == ("Threads", ActivityCategory.SOCIAL)
    assert resolver.resolve("com.burbn.instagram") == ("Instagram", ActivityCategory.SOCIAL)
    assert resolver.resolve("com.facebook.Facebook") == ("Facebook", ActivityCategory.SOCIAL)
    assert resolver.resolve("com.facebook.Messenger") == ("Messenger", ActivityCategory.SOCIAL)
    assert resolver.resolve("com.facebook.orca") == ("Messenger", ActivityCategory.SOCIAL)
    assert resolver.resolve("com.joshua.jptt") == ("JPTT", ActivityCategory.ENTERTAINMENT)
    assert resolver.resolve("com.dcard.dcard") == ("Dcard", ActivityCategory.ENTERTAINMENT)
    assert resolver.resolve("com.google.gmail") == ("Gmail", ActivityCategory.PRODUCTIVITY)
    assert resolver.resolve("com.apple.mobilemail") == ("Mail", ActivityCategory.PRODUCTIVITY)
    assert resolver.resolve("com.google.ios.youtube") == ("YouTube", ActivityCategory.ENTERTAINMENT)
    assert resolver.resolve("jp.naver.line") == ("LINE", ActivityCategory.COMMUNICATION)
    assert resolver.resolve("com.custom.reader") == ("MyReader", ActivityCategory.READING)
    assert humanize_bundle_id("com.acme.focus-timer") == "Focus Timer"

    dev_id, dev_name = resolve_ios_device_identity(
        "A1B2C3D4-E5F6-7890",
        model="iPhone16,2",
    )
    assert dev_id == "iphone-a1b2c3d4e5f6"
    assert dev_name == "iPhone 15 Pro Max"

    t = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
    assert abs((cocoa_to_utc(utc_to_cocoa(t)) - t).total_seconds()) < 1e-6


def test_inspect_and_read_knowledge_db_filters_mac_and_privacy(tmp_path: Path) -> None:
    db_path = tmp_path / "knowledgeC.db"
    anchor = datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC)
    _create_synthetic_knowledge_db(db_path, anchor)

    diag = inspect_knowledge_db(db_path=db_path)
    assert diag.exists is True
    assert diag.readable is True
    assert diag.error == ""
    assert diag.local_mac_rows_skipped == 1
    assert len(diag.remote_devices) == 1
    assert diag.remote_devices[0].device_name == "iPhone 15 Pro Max"
    assert diag.remote_devices[0].usage_rows == 4
    assert diag.remote_devices[0].web_rows == 2

    privacy = PrivacyFilter(
        denylist_apps=["1Password"],
        denylist_domains=["accounts.google.com"],
        title_mode=TitleMode.HASH,
    )
    result = read_ios_screentime_events(
        db_path=db_path,
        privacy=privacy,
        categorizer=ActivityCategorizer(),
        include_web_usage=True,
    )

    assert result.rows_scanned == 6  # local Mac row (Z_PK=1) excluded by SQL
    assert result.rows_dropped == 2  # 1Password + accounts.google.com
    assert result.max_pk == 7
    # 3 regular events + 2 midnight-split YouTube segments = 5 canonical events
    assert len(result.events) == 5
    assert all(ev.source == SOURCE_IOS_SCREENTIME for ev in result.events)
    assert all(ev.device_name == "iPhone 15 Pro Max" for ev in result.events)

    app_names = [ev.app_name for ev in result.events]
    assert app_names.count("Threads") == 1
    assert app_names.count("Instagram") == 1
    assert app_names.count("threads.com") == 1
    assert app_names.count("YouTube") == 2
    assert "Visual Studio Code" not in app_names
    assert "1Password" not in app_names
    assert "accounts.google.com" not in app_names

    # Verify zero URL path/query leakage on webUsage
    web_ev = next(ev for ev in result.events if ev.app_name == "threads.com")
    assert web_ev.category == ActivityCategory.SOCIAL
    assert "secret=1" not in web_ev.model_dump_json()

    # Verify midnight split durations (5m before midnight + 5m after midnight)
    yt_events = [ev for ev in result.events if ev.app_name == "YouTube"]
    assert sorted(ev.started_at.date().isoformat() for ev in yt_events) == [
        "2026-12-22",
        "2026-12-23",
    ]
    assert all(ev.duration_sec == 300 for ev in yt_events)


def test_runner_ios_incremental_watermark_and_missing_db_graceful(tmp_path: Path) -> None:
    db_path = tmp_path / "knowledgeC.db"
    anchor = datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC)
    _create_synthetic_knowledge_db(db_path, anchor)

    cfg = CollectorConfig(
        device_id="macos-test",
        spool_path=str(tmp_path / "spool.db"),
        enable_ios_screentime=True,
        ios_knowledge_db_path=str(db_path),
    )
    runner = CollectorRunner(
        config=cfg,
        logger=configure_logging(),
        sensor=StaticWindowSensor([]),
        transport=_FakeTransport(),
        enable_loopback=False,
    )
    try:
        # First sync enqueues 5 canonical events and advances watermark to Z_PK=7.
        first = runner.sync_ios_once()
        assert first["status"] == "ok"
        assert first["enqueued"] == 5
        assert first["watermark_z_pk"] == 7

        # Immediate second sync scans 0 new rows (watermark skips Z_PK <= 7).
        second = runner.sync_ios_once()
        assert second["status"] == "ok"
        assert second["rows_scanned"] == 0
        assert second["enqueued"] == 0

        # Append one brand-new synced iPhone row (Z_PK=8) -> only that row is ingested.
        conn = sqlite3.connect(str(db_path))
        with conn:
            conn.execute(
                """
                INSERT INTO ZOBJECT (
                    Z_PK, ZSTREAMNAME, ZVALUESTRING, ZSTARTDATE, ZENDDATE,
                    ZSOURCE, ZSTRUCTUREDMETADATA
                )
                VALUES (?, '/app/usage', 'jp.naver.line', ?, ?, 2, NULL)
                """,
                (
                    8,
                    utc_to_cocoa(anchor - timedelta(minutes=5)),
                    utc_to_cocoa(anchor - timedelta(minutes=2)),
                ),
            )
        conn.close()

        third = runner.sync_ios_once()
        assert third["status"] == "ok"
        assert third["rows_scanned"] == 1
        assert third["enqueued"] == 1
        assert third["watermark_z_pk"] == 8

        # Resetting watermark re-scans all rows but enqueues 0 duplicates (UUIDv5 idempotency).
        replay = runner.sync_ios_once(reset_watermark=True)
        assert replay["status"] == "ok"
        assert replay["rows_scanned"] == 7
        assert replay["enqueued"] == 0

        # Missing DB skips gracefully without raising.
        missing = runner.sync_ios_once(db_path=tmp_path / "missing.db")
        assert missing["status"] == "skipped"
        assert missing["enqueued"] == 0
    finally:
        runner._spool.close()
