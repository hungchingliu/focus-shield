from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from focus_shield.contracts import (
    ActivityCategory,
    AlertRuleId,
    AlertSeverity,
    RawActivityEvent,
)
from focus_shield_stream.alert_engine import AlertEngineConfig, SlidingWindowAlertEngine
from focus_shield_stream.config import StreamWorkerSettings
from focus_shield_stream.postgres_sink import PostgresAlertSink
from focus_shield_stream.s3_archiver import S3ColdArchiver


def _make_event(
    *,
    started_at: datetime,
    duration_sec: int = 300,
    category: ActivityCategory = ActivityCategory.SOCIAL,
    app_name: str = "Instagram",
    device_id: str = "iphone-15-pro",
    source: str = "ios-screentime-mock",
) -> RawActivityEvent:
    return RawActivityEvent(
        event_id=uuid4(),
        source=source,
        device_id=device_id,
        device_name="iPhone 15 Pro",
        app_name=app_name,
        title="Session",
        category=category,
        started_at=started_at,
        ended_at=started_at + timedelta(seconds=duration_sec),
        duration_sec=duration_sec,
        metadata={},
    )


def test_doomscrolling_streak_and_cooldown_deduplication() -> None:
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            doomscrolling_window_sec=1800,
            doomscrolling_threshold_sec=1200,
            doomscrolling_critical_sec=2400,
            cooldown_sec=900,
            ping_burst_threshold=50,
            daily_budget_warning_sec=99999,
            marathon_warning_sec=99999,
        )
    )
    base = datetime(2026, 12, 18, 14, 0, 0, tzinfo=UTC)

    # First two 8-minute sessions = 960s (< 1200s threshold) -> no alert
    assert engine.evaluate(_make_event(started_at=base, duration_sec=480)) == []
    assert (
        engine.evaluate(_make_event(started_at=base + timedelta(minutes=8), duration_sec=480)) == []
    )

    # Third 6-minute session -> 1320s (>= 1200s) -> WARNING alert
    alerts = engine.evaluate(
        _make_event(started_at=base + timedelta(minutes=16), duration_sec=360)
    )
    assert len(alerts) == 1
    assert alerts[0].rule_id == AlertRuleId.DOOMSCROLLING_STREAK
    assert alerts[0].severity == AlertSeverity.WARNING
    assert alerts[0].observed_value == 1320.0

    # Immediate follow-up within 15-min cooldown -> deduplicated (no duplicate alert)
    assert (
        engine.evaluate(_make_event(started_at=base + timedelta(minutes=22), duration_sec=360))
        == []
    )

    # After cooldown expires with a 40-min YouTube binge (>= 2400s) -> CRITICAL alert
    late_alerts = engine.evaluate(
        _make_event(
            started_at=base + timedelta(minutes=38),
            duration_sec=2400,
            category=ActivityCategory.ENTERTAINMENT,
            app_name="YouTube",
        )
    )
    assert len(late_alerts) == 1
    assert late_alerts[0].severity == AlertSeverity.CRITICAL


def test_ping_burst_fires_on_interruptions_and_ignores_productive_tab_hops() -> None:
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            ping_burst_window_sec=600,
            ping_burst_threshold=5,
            cooldown_sec=900,
            marathon_warning_sec=99999,
        )
    )
    base = datetime(2026, 12, 18, 8, 0, 0, tzinfo=UTC)

    # Pure Productivity -> Productivity switching (e.g. GitHub <-> AWS <-> IDE) must NOT alert
    prod_fired = []
    for idx in range(8):
        ev = _make_event(
            started_at=base + timedelta(seconds=idx * 20),
            duration_sec=15,
            category=ActivityCategory.PRODUCTIVITY,
            app_name=f"prod-tab-{idx}",
            source="browser-ext",
        )
        prod_fired.extend(engine.evaluate(ev))
    assert prod_fired == []

    # Rapid Communication/Social interruptions MUST fire ping_burst
    fired = []
    for idx in range(5):
        ev = _make_event(
            started_at=base + timedelta(minutes=3, seconds=idx * 15),
            duration_sec=30,
            category=ActivityCategory.COMMUNICATION,
            app_name="Slack",
            source="chat-ping-mock",
        )
        fired.extend(engine.evaluate(ev))

    assert len(fired) == 1
    assert fired[0].rule_id == AlertRuleId.PING_BURST
    assert fired[0].observed_value == 5.0
    assert fired[0].metadata["domain"] == "focus_hygiene"


def test_late_night_guard_requires_min_duration_and_quiet_hours() -> None:
    # Default timezone is Asia/Taipei (UTC+8): quiet hours 23:00-05:59 TPE = 15:00-21:59 UTC
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            late_night_start_hour_utc=23,
            late_night_end_hour_utc=6,
            late_night_min_duration_sec=180,
            timezone_name="Asia/Taipei",
            doomscrolling_threshold_sec=99999,
            ping_burst_threshold=99,
            daily_budget_warning_sec=99999,
            marathon_warning_sec=99999,
        )
    )
    # 08:00 UTC = 16:00 Asia/Taipei (daytime) -> no alert
    daytime = _make_event(started_at=datetime(2026, 12, 18, 8, 0, 0, tzinfo=UTC), duration_sec=300)
    assert engine.evaluate(daytime) == []

    # 15:20 UTC = 23:20 Asia/Taipei short 30s glance (< 180s) -> suppressed
    glance = _make_event(
        started_at=datetime(2026, 12, 18, 15, 20, 0, tzinfo=UTC),
        duration_sec=30,
        app_name="threads.com",
    )
    assert engine.evaluate(glance) == []

    # 15:25 UTC = 23:25 Asia/Taipei 160s more -> cumulative 190s (>= 180s) -> WARNING alert
    night = _make_event(
        started_at=datetime(2026, 12, 18, 15, 25, 0, tzinfo=UTC),
        duration_sec=160,
        app_name="threads.com",
    )
    alerts = engine.evaluate(night)
    assert len(alerts) == 1
    assert alerts[0].rule_id == AlertRuleId.LATE_NIGHT_GUARD
    assert alerts[0].severity == AlertSeverity.WARNING
    assert "23:25 (Asia/Taipei)" in alerts[0].message
    assert alerts[0].metadata["timezone"] == "Asia/Taipei"

    # Explicit UTC override still works cleanly
    utc_engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            late_night_start_hour_utc=23,
            late_night_end_hour_utc=6,
            late_night_min_duration_sec=120,
            timezone_name="UTC",
            doomscrolling_threshold_sec=99999,
            ping_burst_threshold=99,
            daily_budget_warning_sec=99999,
            marathon_warning_sec=99999,
        )
    )
    assert (
        utc_engine.evaluate(
            _make_event(started_at=datetime(2026, 12, 18, 15, 30, 0, tzinfo=UTC), duration_sec=180)
        )
        == []
    )
    utc_alerts = utc_engine.evaluate(
        _make_event(started_at=datetime(2026, 12, 18, 23, 30, 0, tzinfo=UTC), duration_sec=180)
    )
    assert len(utc_alerts) == 1
    assert "23:30 (UTC)" in utc_alerts[0].message


def test_daily_distraction_budget_aggregates_across_devices() -> None:
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            daily_budget_warning_sec=3600,
            daily_budget_critical_sec=7200,
            doomscrolling_threshold_sec=99999,
            ping_burst_threshold=99,
            marathon_warning_sec=99999,
            timezone_name="Asia/Taipei",
        )
    )
    # 04:00 UTC = 12:00 Asia/Taipei (daytime)
    base = datetime(2026, 12, 23, 4, 0, 0, tzinfo=UTC)
    # 35m on Mac Chrome -> under 60m budget
    assert (
        engine.evaluate(
            _make_event(
                started_at=base,
                duration_sec=2100,
                device_id="macos-laptop",
                app_name="youtube.com",
                category=ActivityCategory.ENTERTAINMENT,
            )
        )
        == []
    )
    # 30m on iPhone -> 65m combined -> WARNING fires once
    warn = engine.evaluate(
        _make_event(
            started_at=base + timedelta(hours=1),
            duration_sec=1800,
            device_id="iphone-15-plus",
            app_name="Instagram",
            category=ActivityCategory.SOCIAL,
        )
    )
    assert len(warn) == 1
    assert warn[0].rule_id == AlertRuleId.DAILY_DISTRACTION_BUDGET
    assert warn[0].severity == AlertSeverity.WARNING
    assert warn[0].observed_value == 3900.0

    # Additional 60m -> 125m combined -> CRITICAL fires
    crit = engine.evaluate(
        _make_event(
            started_at=base + timedelta(hours=3),
            duration_sec=3600,
            device_id="iphone-15-plus",
            app_name="JPTT",
            category=ActivityCategory.ENTERTAINMENT,
        )
    )
    assert len(crit) == 1
    assert crit[0].rule_id == AlertRuleId.DAILY_DISTRACTION_BUDGET
    assert crit[0].severity == AlertSeverity.CRITICAL


def test_marathon_screen_fatigue_resets_after_break() -> None:
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            marathon_warning_sec=5400,
            marathon_critical_sec=9000,
            marathon_break_gap_sec=300,
            ping_burst_threshold=99,
            cooldown_sec=900,
        )
    )
    base = datetime(2026, 12, 23, 2, 0, 0, tzinfo=UTC)
    # 50m + 45m continuous Productivity (no gap > 5m) -> 95m -> WARNING
    assert (
        engine.evaluate(
            _make_event(
                started_at=base,
                duration_sec=3000,
                category=ActivityCategory.PRODUCTIVITY,
                app_name="Antigravity",
            )
        )
        == []
    )
    warn = engine.evaluate(
        _make_event(
            started_at=base + timedelta(seconds=3060),
            duration_sec=2700,
            category=ActivityCategory.PRODUCTIVITY,
            app_name="Antigravity",
        )
    )
    assert len(warn) == 1
    assert warn[0].rule_id == AlertRuleId.MARATHON_SCREEN_FATIGUE
    assert warn[0].severity == AlertSeverity.WARNING

    # Take a 10-minute break (> 300s) -> streak resets, 30m session does NOT alert
    after_break = engine.evaluate(
        _make_event(
            started_at=base + timedelta(seconds=3060 + 2700 + 600),
            duration_sec=1800,
            category=ActivityCategory.PRODUCTIVITY,
            app_name="Antigravity",
        )
    )
    assert after_break == []


class _FakeCursor:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict[str, Any] | None]] = []

    def execute(self, query: str, params: dict[str, Any] | None = None) -> None:
        self.executed.append((query, params))

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _FakeConn:
    def __init__(self) -> None:
        self.cursor_obj = _FakeCursor()
        self.commits = 0
        self.rollbacks = 0

    def cursor(self) -> _FakeCursor:
        return self.cursor_obj

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        return None


def test_postgres_alert_sink_schema_and_idempotent_upsert() -> None:
    conn = _FakeConn()
    sink = PostgresAlertSink(StreamWorkerSettings(), conn=conn)
    sink.ensure_schema()
    assert conn.commits == 1
    assert "CREATE TABLE IF NOT EXISTS focus_alerts" in conn.cursor_obj.executed[0][0]

    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(doomscrolling_threshold_sec=60, ping_burst_threshold=99)
    )
    alert = engine.evaluate(
        _make_event(started_at=datetime(2026, 12, 18, 14, 0, 0, tzinfo=UTC), duration_sec=120)
    )[0]
    sink.persist_alert(alert)
    assert conn.commits == 2
    assert "ON CONFLICT (alert_id) DO NOTHING" in conn.cursor_obj.executed[1][0]


class _FakeS3Client:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.objects: list[dict[str, Any]] = []

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str,
        ContentEncoding: str,
    ) -> dict[str, str]:
        if self.fail:
            raise RuntimeError("simulated s3 failure")
        self.objects.append(
            {
                "Bucket": Bucket,
                "Key": Key,
                "Body": Body,
                "ContentType": ContentType,
                "ContentEncoding": ContentEncoding,
            }
        )
        return {"ETag": "ok"}


def test_s3_cold_archiver_batches_and_preserves_buffer_on_failure() -> None:
    s3 = _FakeS3Client()
    archiver = S3ColdArchiver(
        s3_client=s3,
        bucket="focus-shield-raw-logs",
        max_batch_events=2,
        flush_interval_sec=30.0,
    )
    assert archiver.should_flush() is False

    archiver.add_line(
        source="ios-screentime-mock",
        event_date=date(2026, 12, 18),
        raw_json_line='{"event_id":"1"}',
    )
    assert archiver.should_flush() is False

    archiver.add_line(
        source="ios-screentime-mock",
        event_date=date(2026, 12, 18),
        raw_json_line='{"event_id":"2"}',
    )
    assert archiver.should_flush() is True

    keys = archiver.flush()
    assert len(keys) == 1
    assert keys[0].startswith("raw/ios-screentime-mock/dt=2026-12-18/stream-")
    assert archiver.buffered_count == 0
    lines = gzip.decompress(s3.objects[0]["Body"]).decode("utf-8").strip().splitlines()
    assert lines == ['{"event_id":"1"}', '{"event_id":"2"}']

    # Failure preserves buffer so caller does not commit Kafka offset
    failing_archiver = S3ColdArchiver(
        s3_client=_FakeS3Client(fail=True),
        bucket="focus-shield-raw-logs",
        max_batch_events=1,
    )
    failing_archiver.add_line(
        source="chat-ping-mock",
        event_date=date(2026, 12, 18),
        raw_json_line='{"event_id":"3"}',
    )
    with pytest.raises(RuntimeError, match="simulated s3 failure"):
        failing_archiver.flush()
    assert failing_archiver.buffered_count == 1
