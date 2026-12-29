from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import Request
from fastapi.testclient import TestClient

from focus_shield.contracts import (
    AlertRuleId,
    AlertSeverity,
    AppBreakdownItem,
    CategoryBreakdownItem,
    DailyTrendPoint,
    DeviceItem,
    FocusAlertEvent,
    RawEventDrilldownItem,
)
from focus_shield_api.app import create_app
from focus_shield_api.config import ApiMode, ApiSettings
from focus_shield_api.insights import AlertSummaryRow
from focus_shield_api.metrics import ApiMetrics


class FakePostgresRepo:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy

    async def ping(self) -> bool:
        return self.healthy

    async def close(self) -> None:
        return None

    async def list_devices(self) -> list[DeviceItem]:
        return [DeviceItem(device_id="iphone-15-pro", device_name="iPhone 15 Pro")]

    async def get_daily_trends(
        self,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> list[DailyTrendPoint]:
        return [
            DailyTrendPoint(
                metric_date=date(2026, 12, 14),
                total_duration_sec=5400,
                session_count=6,
                unique_apps_count=3,
                top_category="Social",
                top_app="Instagram",
            )
        ]

    async def get_category_breakdown(
        self,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> list[CategoryBreakdownItem]:
        return [
            CategoryBreakdownItem(
                category="Social",
                total_duration_sec=3600,
                session_count=4,
                share_pct=66.67,
            ),
            CategoryBreakdownItem(
                category="Entertainment",
                total_duration_sec=1800,
                session_count=2,
                share_pct=33.33,
            ),
        ]

    async def get_app_breakdown(
        self,
        metric_date: date,
        end_date: date | None = None,
        device_id: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AppBreakdownItem], int]:
        items = [
            AppBreakdownItem(
                metric_date=metric_date,
                device_id="iphone-15-pro",
                device_name="iPhone 15 Pro",
                source="ios-screentime-mock",
                app_name="Instagram",
                category="Social",
                total_duration_sec=3600,
                session_count=4,
                avg_session_sec=900,
                peak_hour_utc=20,
                sample_title="Reels feed",
            )
        ]
        if category is not None:
            items = [i for i in items if i.category == category]
        return items[offset : offset + limit], len(items)

    async def list_alerts(
        self,
        *,
        device_id: str | None = None,
        rule_id: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> tuple[list[FocusAlertEvent], int]:
        items = [
            FocusAlertEvent(
                alert_id=UUID("550e8400-e29b-41d4-a716-446655440777"),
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
                triggered_at=datetime(2026, 12, 18, 14, 0, 0, tzinfo=UTC),
                metadata={"last_app": "Instagram"},
            )
        ]
        if device_id is not None:
            items = [i for i in items if i.device_id == device_id]
        if rule_id is not None:
            items = [i for i in items if i.rule_id.value == rule_id]
        if severity is not None:
            items = [i for i in items if i.severity.value == severity]
        return items[:limit], len(items)

    async def get_alert_summary_rows(
        self,
        *,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
        alert_timezone: str = "Asia/Taipei",
    ) -> list[AlertSummaryRow]:
        rows = [
            AlertSummaryRow(
                metric_date=date(2026, 12, 14),
                device_id="iphone-15-pro",
                device_name="iPhone 15 Pro",
                rule_id=AlertRuleId.DOOMSCROLLING_STREAK.value,
                severity=AlertSeverity.WARNING.value,
                alert_count=2,
                avg_observed_value=1400.0,
                max_observed_value=1560.0,
                peak_hour_local=22,
                top_app="Instagram",
            )
        ]
        return [
            r
            for r in rows
            if start_date <= r.metric_date <= end_date
            and (device_id is None or r.device_id == device_id)
        ]


class FakeClickHouseRepo:
    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy

    async def ping(self) -> bool:
        return self.healthy

    async def close(self) -> None:
        return None

    async def get_raw_events(
        self,
        metric_date: date,
        end_date: date | None = None,
        device_id: str | None = None,
        app_name: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RawEventDrilldownItem], int]:
        items = [
            RawEventDrilldownItem(
                event_id=UUID("550e8400-e29b-41d4-a716-446655440000"),
                event_date=metric_date,
                source="ios-screentime-mock",
                device_id="iphone-15-pro",
                device_name="iPhone 15 Pro",
                app_name="Instagram",
                title="Reels feed",
                category="Social",
                started_at=datetime(2026, 12, 14, 20, 0, 0, tzinfo=UTC),
                ended_at=datetime(2026, 12, 14, 20, 15, 0, tzinfo=UTC),
                duration_sec=900,
                metadata={"profile": "heavy_sns"},
            )
        ]
        return items[offset : offset + limit], len(items)


def _make_client(*, pg_ok: bool = True, ch_ok: bool = True) -> TestClient:
    app = create_app(
        pg_repo=FakePostgresRepo(healthy=pg_ok),
        ch_repo=FakeClickHouseRepo(healthy=ch_ok),
        metrics=ApiMetrics(),
    )
    return TestClient(app)


def test_health_and_ready_endpoints() -> None:
    client = _make_client()
    assert client.get("/health").json() == {"status": "ok"}

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ok", "postgres": "ok", "clickhouse": "ok"}


def test_ready_returns_503_with_error_envelope_when_dependency_down() -> None:
    client = _make_client(ch_ok=False)
    res = client.get("/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
    assert "clickhouse" in body["error"]["message"]


def test_openapi_and_swagger_ui_available() -> None:
    client = _make_client()
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    spec = openapi.json()
    assert spec["info"]["title"] == "FocusShield Screen Time DataHub API"
    assert "/v1/trends/daily" in spec["paths"]
    assert "/v1/drilldown/events" in spec["paths"]

    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "swagger-ui" in docs.text.lower()


def test_analytics_and_drilldown_routes() -> None:
    client = _make_client()

    devices = client.get("/v1/devices")
    assert devices.status_code == 200
    assert devices.json()["items"][0]["device_id"] == "iphone-15-pro"

    trends = client.get("/v1/trends/daily?from=2026-12-12&to=2026-12-14")
    assert trends.status_code == 200
    assert trends.json()["start_date"] == "2026-12-12"
    assert trends.json()["items"][0]["total_duration_sec"] == 5400

    categories = client.get("/v1/breakdown/categories?from=2026-12-12&to=2026-12-14")
    assert categories.status_code == 200
    assert categories.json()["total_duration_sec"] == 5400
    assert len(categories.json()["items"]) == 2

    apps = client.get("/v1/breakdown/apps?date=2026-12-14&category=Social")
    assert apps.status_code == 200
    assert apps.json()["total"] == 1
    assert apps.json()["items"][0]["app_name"] == "Instagram"

    apps_range = client.get(
        "/v1/breakdown/apps?from=2026-12-12&to=2026-12-14&category=Social"
    )
    assert apps_range.status_code == 200
    assert apps_range.json()["start_date"] == "2026-12-12"
    assert apps_range.json()["end_date"] == "2026-12-14"
    assert apps_range.json()["total"] == 1

    events = client.get("/v1/drilldown/events?date=2026-12-14&app_name=Instagram")
    assert events.status_code == 200
    assert events.json()["total"] == 1
    assert events.json()["items"][0]["title"] == "Reels feed"

    events_range = client.get(
        "/v1/drilldown/events?from=2026-12-12&to=2026-12-14&app_name=Instagram"
    )
    assert events_range.status_code == 200
    assert events_range.json()["start_date"] == "2026-12-12"
    assert events_range.json()["end_date"] == "2026-12-14"
    assert events_range.json()["total"] == 1


def test_invalid_date_range_returns_standard_error_envelope() -> None:
    client = _make_client()
    res = client.get("/v1/trends/daily?from=2026-12-15&to=2026-12-14")
    assert res.status_code == 400
    assert res.json() == {
        "error": {
            "code": "INVALID_DATE_RANGE",
            "message": "'from' date must be on or before 'to' date.",
        }
    }


def test_date_range_too_large_rejected() -> None:
    client = _make_client()
    res = client.get("/v1/breakdown/categories?from=2026-01-01&to=2026-12-31")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "DATE_RANGE_TOO_LARGE"


def test_validation_error_uses_error_envelope() -> None:
    client = _make_client()
    res = client.get("/v1/drilldown/events?date=not-a-date")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_prometheus_metrics_increment_with_route_template() -> None:
    client = _make_client()
    client.get("/v1/devices")
    metrics_res = client.get("/metrics")
    assert metrics_res.status_code == 200
    assert "focus_shield_api_requests_total" in metrics_res.text
    assert 'path="/v1/devices"' in metrics_res.text
    assert "focus_shield_api_request_duration_seconds" in metrics_res.text


class _FakeProducer:
    def __init__(self) -> None:
        self.published: list[tuple[str, str]] = []

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish_event(self, *, key: str, raw_json: str) -> int:
        self.published.append((key, raw_json))
        return 1


class _FakeAlertSubscriber:
    async def subscribe(self, request: Request) -> AsyncIterator[str]:
        yield ": connected\n\n"
        yield 'event: alert\ndata: {"rule_id":"ping_burst"}\n\n'


def test_ingest_alerts_and_sse_endpoints() -> None:
    producer = _FakeProducer()
    app = create_app(
        settings=ApiSettings(ingest_api_key="secret-test-key"),
        pg_repo=FakePostgresRepo(),
        ch_repo=FakeClickHouseRepo(),
        event_producer=producer,
        alert_subscriber=_FakeAlertSubscriber(),
        metrics=ApiMetrics(),
    )
    client = TestClient(app)

    # Auth required
    unauth = client.post("/v1/ingest/events", json={"events": [{"bad": True}]})
    assert unauth.status_code == 401
    assert unauth.json()["error"]["code"] == "INVALID_API_KEY"

    # Invalid event payload rejected
    bad = client.post(
        "/v1/ingest/events",
        headers={"X-API-Key": "secret-test-key"},
        json={"events": [{"not_valid": 1}]},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_EVENT_PAYLOAD"

    # Valid event published keyed by device_id
    valid_event = {
        "event_id": "550e8400-e29b-41d4-a716-446655440888",
        "source": "ios-screentime-mock",
        "device_id": "iphone-15-pro",
        "device_name": "iPhone 15 Pro",
        "app_name": "Instagram",
        "title": "Reels",
        "category": "Social",
        "started_at": "2026-12-18T14:00:00Z",
        "ended_at": "2026-12-18T14:15:00Z",
        "duration_sec": 900,
        "metadata": {},
    }
    ok = client.post(
        "/v1/ingest/events",
        headers={"X-API-Key": "secret-test-key"},
        json={"events": [valid_event]},
    )
    assert ok.status_code == 202
    assert ok.json() == {"accepted": 1, "topic": "focus_shield.events", "partitions": [1]}
    assert len(producer.published) == 1
    assert producer.published[0][0] == "iphone-15-pro"

    # Historical alerts query
    alerts = client.get("/v1/alerts?rule_id=doomscrolling_streak")
    assert alerts.status_code == 200
    assert alerts.json()["total"] == 1
    assert alerts.json()["items"][0]["rule_id"] == "doomscrolling_streak"

    # SSE live alert stream
    sse = client.get("/v1/stream/alerts")
    assert sse.status_code == 200
    assert "text/event-stream" in sse.headers["content-type"]
    assert 'event: alert\ndata: {"rule_id":"ping_burst"}' in sse.text


def test_api_mode_query_and_ingest_isolation() -> None:
    query_client = TestClient(
        create_app(
            settings=ApiSettings(api_mode=ApiMode.QUERY),
            pg_repo=FakePostgresRepo(),
            ch_repo=FakeClickHouseRepo(),
            alert_subscriber=_FakeAlertSubscriber(),
            metrics=ApiMetrics(),
        )
    )
    assert query_client.get("/v1/devices").status_code == 200
    assert query_client.post("/v1/ingest/events", json={"events": []}).status_code == 404

    ingest_client = TestClient(
        create_app(
            settings=ApiSettings(api_mode=ApiMode.INGEST, ingest_api_key="k"),
            event_producer=_FakeProducer(),
            metrics=ApiMetrics(),
        )
    )
    assert ingest_client.get("/ready").json() == {
        "status": "ok",
        "postgres": "skipped",
        "clickhouse": "skipped",
    }
    assert ingest_client.get("/v1/devices").status_code == 404
