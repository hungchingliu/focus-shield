from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from focus_shield.contracts import (
    AlertDomain,
    AlertRuleId,
    AlertSeverity,
    AppBreakdownItem,
    CategoryBreakdownItem,
    DailyTrendPoint,
    DeviceItem,
    FocusAlertEvent,
    MitigationPriority,
    RawEventDrilldownItem,
)
from focus_shield_api.app import create_app
from focus_shield_api.insights import (
    AlertSummaryRow,
    build_alert_trends,
    build_focus_insights,
)
from focus_shield_api.metrics import ApiMetrics


def test_build_alert_trends_zero_fills_dates_and_computes_period_delta() -> None:
    current = [
        AlertSummaryRow(
            metric_date=date(2026, 12, 23),
            device_id="iphone-15-plus",
            device_name="iPhone 15 Plus",
            rule_id=AlertRuleId.DOOMSCROLLING_STREAK.value,
            severity=AlertSeverity.CRITICAL.value,
            alert_count=1,
            avg_observed_value=2696.0,
            max_observed_value=2696.0,
            peak_hour_local=2,
            top_app="Instagram",
        ),
        AlertSummaryRow(
            metric_date=date(2026, 12, 24),
            device_id="macos-laptop",
            device_name="MacBook",
            rule_id=AlertRuleId.LATE_NIGHT_GUARD.value,
            severity=AlertSeverity.WARNING.value,
            alert_count=2,
            avg_observed_value=900.0,
            max_observed_value=1200.0,
            peak_hour_local=1,
            top_app="dcard.tw",
        ),
    ]
    prev = [
        AlertSummaryRow(
            metric_date=date(2026, 12, 21),
            device_id="iphone-15-plus",
            device_name="iPhone 15 Plus",
            rule_id=AlertRuleId.DOOMSCROLLING_STREAK.value,
            severity=AlertSeverity.WARNING.value,
            alert_count=6,
            avg_observed_value=1400.0,
            max_observed_value=1800.0,
            peak_hour_local=23,
            top_app="Instagram",
        )
    ]

    trends = build_alert_trends(
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 24),
        device_id=None,
        current_rows=current,
        prev_rows=prev,
    )
    assert len(trends.items) == 3
    assert trends.items[0].metric_date == date(2026, 12, 22)
    assert trends.items[0].total_alerts == 0
    assert trends.items[1].doomscrolling_count == 1
    assert trends.items[1].critical_count == 1
    assert trends.items[2].late_night_count == 2
    assert trends.total_alerts == 3
    assert trends.prev_period_alerts == 6
    assert trends.delta_pct == -50.0
    assert trends.peak_hour_local == 1
    assert len(trends.by_rule) == 2
    assert trends.by_rule[0].rule_id == AlertRuleId.LATE_NIGHT_GUARD.value
    assert trends.by_rule[0].domain == AlertDomain.RECOVERY


def test_build_focus_insights_generates_prioritized_evidence_and_positive_cards() -> None:
    alert_rows = [
        AlertSummaryRow(
            metric_date=date(2026, 12, 23),
            device_id="iphone-15-plus",
            device_name="iPhone 15 Plus",
            rule_id=AlertRuleId.DOOMSCROLLING_STREAK.value,
            severity=AlertSeverity.CRITICAL.value,
            alert_count=1,
            avg_observed_value=2696.0,
            max_observed_value=2696.0,
            peak_hour_local=2,
            top_app="Instagram",
        ),
        AlertSummaryRow(
            metric_date=date(2026, 12, 23),
            device_id="iphone-15-plus",
            device_name="iPhone 15 Plus",
            rule_id=AlertRuleId.LATE_NIGHT_GUARD.value,
            severity=AlertSeverity.WARNING.value,
            alert_count=3,
            avg_observed_value=1200.0,
            max_observed_value=1500.0,
            peak_hour_local=1,
            top_app="JPTT",
        ),
    ]
    alert_trends = build_alert_trends(
        start_date=date(2026, 12, 23),
        end_date=date(2026, 12, 24),
        device_id=None,
        current_rows=alert_rows,
        prev_rows=[],
    )
    insights = build_focus_insights(
        start_date=date(2026, 12, 23),
        end_date=date(2026, 12, 24),
        device_id=None,
        daily_trends=[
            DailyTrendPoint(
                metric_date=date(2026, 12, 23),
                total_duration_sec=36000,
                session_count=200,
                unique_apps_count=30,
                top_category="Productivity",
                top_app="Antigravity",
            )
        ],
        categories=[
            CategoryBreakdownItem(
                category="Productivity",
                total_duration_sec=22000,
                session_count=120,
                share_pct=61.1,
            ),
            CategoryBreakdownItem(
                category="Social",
                total_duration_sec=9000,
                session_count=50,
                share_pct=25.0,
            ),
            CategoryBreakdownItem(
                category="Entertainment",
                total_duration_sec=5000,
                session_count=30,
                share_pct=13.9,
            ),
        ],
        alert_trends=alert_trends,
        alert_rows=alert_rows,
    )

    assert 0 <= insights.health.score <= 100
    assert insights.health.productive_share_pct == 61.1
    assert insights.health.distraction_share_pct == 38.9
    assert insights.health.late_night_alerts == 3
    # High-priority mitigations come first, followed by positive reinforcement
    assert insights.recommendations[0].priority == MitigationPriority.HIGH
    rule_ids = [r.rule_id for r in insights.recommendations]
    assert AlertRuleId.DOOMSCROLLING_STREAK.value in rule_ids
    assert AlertRuleId.LATE_NIGHT_GUARD.value in rule_ids
    assert "focus_balance" in rule_ids
    doom_rec = next(
        r for r in insights.recommendations if r.rule_id == AlertRuleId.DOOMSCROLLING_STREAK.value
    )
    assert "Instagram" in doom_rec.title
    assert len(doom_rec.next_steps) >= 2


class _FakePgRepo:
    async def ping(self) -> bool:
        return True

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
                category="Productivity",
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
        return [], 0

    async def list_alerts(
        self,
        *,
        device_id: str | None = None,
        rule_id: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> tuple[list[FocusAlertEvent], int]:
        return [], 0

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


class _FakeChRepo:
    async def ping(self) -> bool:
        return True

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
        return [], 0


def test_api_alert_trends_and_insights_routes() -> None:
    app = create_app(
        pg_repo=_FakePgRepo(),
        ch_repo=_FakeChRepo(),
        metrics=ApiMetrics(),
    )
    client = TestClient(app)

    trends_res = client.get("/v1/alerts/trends?from=2026-12-12&to=2026-12-14")
    assert trends_res.status_code == 200
    body = trends_res.json()
    assert body["total_alerts"] == 2
    assert len(body["items"]) == 3
    assert body["by_rule"][0]["rule_id"] == "doomscrolling_streak"

    insights_res = client.get("/v1/insights/summary?from=2026-12-12&to=2026-12-14")
    assert insights_res.status_code == 200
    ibody = insights_res.json()
    assert 0 <= ibody["health"]["score"] <= 100
    assert len(ibody["recommendations"]) >= 1
    assert ibody["recommendations"][0]["next_steps"]

    bad_range = client.get("/v1/insights/summary?from=2026-12-20&to=2026-12-14")
    assert bad_range.status_code == 400
    assert bad_range.json()["error"]["code"] == "INVALID_DATE_RANGE"
