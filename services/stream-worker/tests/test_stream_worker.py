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


def test_ping_burst_fires_on_rapid_events() -> None:
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(ping_burst_window_sec=300, ping_burst_threshold=5, cooldown_sec=900)
    )
    base = datetime(2026, 12, 18, 15, 0, 0, tzinfo=UTC)

    fired = []
    for idx in range(5):
        ev = _make_event(
            started_at=base + timedelta(seconds=idx * 15),
            duration_sec=30,
            category=ActivityCategory.COMMUNICATION,
            app_name="Slack",
            source="chat-ping-mock",
        )
        fired.extend(engine.evaluate(ev))

    assert len(fired) == 1
    assert fired[0].rule_id == AlertRuleId.PING_BURST
    assert fired[0].observed_value == 5.0


def test_late_night_guard_only_triggers_during_quiet_hours() -> None:
    # Default timezone is Asia/Taipei (UTC+8): quiet hours 23:00-05:59 TPE = 15:00-21:59 UTC
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            late_night_start_hour_utc=23,
            late_night_end_hour_utc=6,
            timezone_name="Asia/Taipei",
            doomscrolling_threshold_sec=99999,
            ping_burst_threshold=99,
        )
    )
    # 08:00 UTC = 16:00 Asia/Taipei (daytime) -> no alert
    daytime = _make_event(started_at=datetime(2026, 12, 18, 8, 0, 0, tzinfo=UTC), duration_sec=120)
    assert engine.evaluate(daytime) == []

    # 15:30 UTC = 23:30 Asia/Taipei (quiet hours) -> WARNING alert in Asia/Taipei
    night = _make_event(
        started_at=datetime(2026, 12, 18, 15, 30, 0, tzinfo=UTC),
        duration_sec=180,
        app_name="threads.com",
    )
    alerts = engine.evaluate(night)
    assert len(alerts) == 1
    assert alerts[0].rule_id == AlertRuleId.LATE_NIGHT_GUARD
    assert alerts[0].severity == AlertSeverity.WARNING
    assert "23:30 (Asia/Taipei)" in alerts[0].message
    assert alerts[0].metadata["timezone"] == "Asia/Taipei"

    # Explicit UTC override still works cleanly
    utc_engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            late_night_start_hour_utc=23,
            late_night_end_hour_utc=6,
            timezone_name="UTC",
            doomscrolling_threshold_sec=99999,
            ping_burst_threshold=99,
        )
    )
    assert (
        utc_engine.evaluate(
            _make_event(started_at=datetime(2026, 12, 18, 15, 30, 0, tzinfo=UTC), duration_sec=120)
        )
        == []
    )
    utc_alerts = utc_engine.evaluate(
        _make_event(started_at=datetime(2026, 12, 18, 23, 30, 0, tzinfo=UTC), duration_sec=120)
    )
    assert len(utc_alerts) == 1
    assert "23:30 (UTC)" in utc_alerts[0].message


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
