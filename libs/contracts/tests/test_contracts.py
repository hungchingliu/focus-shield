from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from focus_shield.contracts import (
    ActivityCategory,
    AlertListResponse,
    AlertRuleId,
    AlertSeverity,
    AppBreakdownItem,
    CategoryBreakdownItem,
    DailyTrendPoint,
    DailyTrendsResponse,
    ErrorDetail,
    ErrorEnvelope,
    FocusAlertEvent,
    RawActivityEvent,
    RawEventDrilldownItem,
    RawPingEvent,
    StreamIngestRequest,
    StreamIngestResponse,
    build_deterministic_alert_id,
    build_raw_s3_key,
    normalize_ping_to_interval,
    parse_raw_record_json,
    parse_s3_event_notification,
    split_event_at_utc_midnight,
)


def _sample_event(
    *,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    duration_sec: int = 1200,
) -> RawActivityEvent:
    start = started_at or datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC)
    end = ended_at or (start + timedelta(seconds=duration_sec))
    return RawActivityEvent(
        event_id=UUID("550e8400-e29b-41d4-a716-446655440000"),
        source="ios-screentime-mock",
        device_id="iphone-15-pro",
        device_name="iPhone 15 Pro",
        app_name="YouTube",
        title="System Design Deep Dive",
        category=ActivityCategory.ENTERTAINMENT,
        started_at=start,
        ended_at=end,
        duration_sec=duration_sec,
        metadata={"pickups": 1},
    )


def test_raw_activity_event_valid_and_timezone_normalized() -> None:
    tz_plus8 = timezone(timedelta(hours=8))
    event = _sample_event(
        started_at=datetime(2026, 12, 14, 21, 0, 0, tzinfo=tz_plus8),
        ended_at=datetime(2026, 12, 14, 21, 20, 0, tzinfo=tz_plus8),
        duration_sec=1200,
    )
    assert event.started_at.tzinfo == UTC
    assert event.started_at.hour == 13
    assert event.ended_at.hour == 13


def test_raw_activity_event_rejects_naive_timestamp() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        _sample_event(
            started_at=datetime(2026, 12, 14, 13, 0, 0),
            ended_at=datetime(2026, 12, 14, 13, 20, 0),
            duration_sec=1200,
        )


def test_raw_activity_event_rejects_mismatched_duration() -> None:
    with pytest.raises(ValidationError, match="duration_sec"):
        _sample_event(
            started_at=datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC),
            ended_at=datetime(2026, 12, 14, 13, 20, 0, tzinfo=UTC),
            duration_sec=600,
        )


def test_raw_activity_event_rejects_non_positive_interval() -> None:
    start = datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC)
    with pytest.raises(ValidationError, match="strictly greater"):
        _sample_event(started_at=start, ended_at=start, duration_sec=10)


def test_split_event_same_day_unchanged() -> None:
    event = _sample_event()
    segments = split_event_at_utc_midnight(event)
    assert segments == [event]


def test_split_event_ending_exact_midnight_unchanged() -> None:
    start = datetime(2026, 12, 14, 23, 50, 0, tzinfo=UTC)
    end = datetime(2026, 12, 15, 0, 0, 0, tzinfo=UTC)
    event = _sample_event(started_at=start, ended_at=end, duration_sec=600)
    assert split_event_at_utc_midnight(event) == [event]


def test_split_event_across_midnight_deterministic() -> None:
    start = datetime(2026, 12, 14, 23, 45, 0, tzinfo=UTC)
    end = datetime(2026, 12, 15, 0, 25, 0, tzinfo=UTC)
    event = _sample_event(started_at=start, ended_at=end, duration_sec=2400)

    first_run = split_event_at_utc_midnight(event)
    second_run = split_event_at_utc_midnight(event)

    assert len(first_run) == 2
    assert first_run == second_run
    assert first_run[0].started_at == start
    assert first_run[0].ended_at == datetime(2026, 12, 15, 0, 0, 0, tzinfo=UTC)
    assert first_run[0].duration_sec == 900
    assert first_run[1].started_at == datetime(2026, 12, 15, 0, 0, 0, tzinfo=UTC)
    assert first_run[1].ended_at == end
    assert first_run[1].duration_sec == 1500
    assert first_run[0].event_id != first_run[1].event_id
    assert first_run[0].event_id != event.event_id


def test_parse_s3_event_notification_decodes_key() -> None:
    key = build_raw_s3_key("ios-screentime-mock", date(2026, 12, 14), "batch-001")
    encoded_key = key.replace("=", "%3D")
    body = json.dumps(
        {
            "Records": [
                {
                    "eventSource": "aws:s3",
                    "eventName": "ObjectCreated:Put",
                    "s3": {
                        "bucket": {"name": "focus-shield-raw-logs"},
                        "object": {"key": encoded_key},
                    },
                }
            ]
        }
    )

    refs = parse_s3_event_notification(body)
    assert len(refs) == 1
    assert refs[0].bucket == "focus-shield-raw-logs"
    assert refs[0].key == key
    assert refs[0].source == "ios-screentime-mock"
    assert refs[0].event_date == date(2026, 12, 14)
    assert refs[0].batch_id == "batch-001"


def test_parse_s3_test_event_returns_empty() -> None:
    body = json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"})
    assert parse_s3_event_notification(body) == []


def test_parse_s3_event_invalid_key_raises() -> None:
    body = json.dumps(
        {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "focus-shield-raw-logs"},
                        "object": {"key": "other/file.txt"},
                    }
                }
            ]
        }
    )
    with pytest.raises(ValueError, match="canonical pattern"):
        parse_s3_event_notification(body)


def test_api_error_envelope_shape() -> None:
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code="INVALID_DATE_RANGE",
            message="'from' date must be on or before 'to' date.",
        )
    )
    assert envelope.model_dump() == {
        "error": {
            "code": "INVALID_DATE_RANGE",
            "message": "'from' date must be on or before 'to' date.",
        }
    }


def test_api_contract_models_validate() -> None:
    trend = DailyTrendsResponse(
        start_date=date(2026, 12, 12),
        end_date=date(2026, 12, 14),
        device_id="iphone-15-pro",
        items=[
            DailyTrendPoint(
                metric_date=date(2026, 12, 14),
                total_duration_sec=3600,
                session_count=5,
                unique_apps_count=3,
                top_category="Social",
                top_app="Instagram",
            )
        ],
    )
    assert len(trend.items) == 1

    cat = CategoryBreakdownItem(
        category="Social",
        total_duration_sec=1800,
        session_count=3,
        share_pct=50.0,
    )
    assert cat.share_pct == 50.0

    app_item = AppBreakdownItem(
        metric_date=date(2026, 12, 14),
        device_id="iphone-15-pro",
        device_name="iPhone 15 Pro",
        source="ios-screentime-mock",
        app_name="YouTube",
        category="Entertainment",
        total_duration_sec=1470,
        session_count=1,
        avg_session_sec=1470,
        peak_hour_utc=13,
        sample_title="System Design Deep Dive",
    )
    assert app_item.peak_hour_utc == 13

    drill = RawEventDrilldownItem(
        event_id=UUID("550e8400-e29b-41d4-a716-446655440000"),
        event_date=date(2026, 12, 14),
        source="ios-screentime-mock",
        device_id="iphone-15-pro",
        device_name="iPhone 15 Pro",
        app_name="YouTube",
        title="System Design Deep Dive",
        category="Entertainment",
        started_at=datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC),
        ended_at=datetime(2026, 12, 14, 13, 24, 30, tzinfo=UTC),
        duration_sec=1470,
        metadata={"pickups": 1},
    )
    assert drill.duration_sec == 1470


def test_raw_ping_normalizes_to_interval_and_splits_midnight() -> None:
    ping = RawPingEvent(
        event_id=UUID("550e8400-e29b-41d4-a716-446655440123"),
        source="chat-ping-mock",
        device_id="macbook-pro-14",
        device_name="MacBook Pro 14",
        app_name="Slack",
        title="#incidents burst",
        category=ActivityCategory.COMMUNICATION,
        observed_at=datetime(2026, 12, 14, 23, 55, 0, tzinfo=UTC),
        heartbeat_sec=600,
        metadata={"mentions": 3},
    )
    interval = normalize_ping_to_interval(ping)
    assert interval.started_at == datetime(2026, 12, 14, 23, 55, 0, tzinfo=UTC)
    assert interval.ended_at == datetime(2026, 12, 15, 0, 5, 0, tzinfo=UTC)
    assert interval.duration_sec == 600
    assert interval.metadata["normalized_from"] == "ping"
    assert interval.metadata["mentions"] == 3

    parsed = parse_raw_record_json(ping.model_dump_json())
    assert parsed == interval

    segments = split_event_at_utc_midnight(parsed)
    assert len(segments) == 2
    assert segments[0].duration_sec == 300
    assert segments[1].duration_sec == 300


def test_parse_raw_record_json_rejects_malformed_json() -> None:
    with pytest.raises(ValidationError):
        parse_raw_record_json("{not-valid-json")


def test_streaming_contracts_and_deterministic_alert_id() -> None:
    aid_1 = build_deterministic_alert_id(
        device_id="iphone-15-pro",
        rule_id=AlertRuleId.DOOMSCROLLING_STREAK,
        window_bucket="2026-12-18T12:00",
    )
    aid_2 = build_deterministic_alert_id(
        device_id="iphone-15-pro",
        rule_id=AlertRuleId.DOOMSCROLLING_STREAK,
        window_bucket="2026-12-18T12:00",
    )
    assert aid_1 == aid_2

    alert = FocusAlertEvent(
        alert_id=aid_1,
        rule_id=AlertRuleId.DOOMSCROLLING_STREAK,
        severity=AlertSeverity.WARNING,
        device_id="iphone-15-pro",
        device_name="iPhone 15 Pro",
        source="ios-screentime-mock",
        title="Doomscrolling streak detected",
        message="22.0m of Social/Entertainment in rolling 30m window",
        window_sec=1800,
        observed_value=1320.0,
        threshold_value=1200.0,
        triggered_at=datetime(2026, 12, 18, 20, 0, 0, tzinfo=timezone(timedelta(hours=8))),
        metadata={"app_name": "Instagram"},
    )
    assert alert.triggered_at.tzinfo == UTC
    assert alert.triggered_at.hour == 12

    alert_list = AlertListResponse(items=[alert], total=1)
    assert alert_list.total == 1

    req = StreamIngestRequest(events=[{"event_id": "abc"}])
    assert len(req.events) == 1
    with pytest.raises(ValidationError):
        StreamIngestRequest(events=[])

    resp = StreamIngestResponse(accepted=1, topic="focus_shield.events", partitions=[0])
    assert resp.accepted == 1


