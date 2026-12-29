from __future__ import annotations

from datetime import date

from fastapi import status

from focus_shield.contracts import (
    AlertListResponse,
    AppBreakdownResponse,
    CategoryBreakdownResponse,
    DailyTrendsResponse,
    DeviceListResponse,
    RawEventDrilldownResponse,
    ReadinessResponse,
)
from focus_shield_api.errors import ApiError
from focus_shield_api.repositories import AnalyticsRepository, DrilldownRepository

MAX_RANGE_DAYS = 90


class AnalyticsService:
    """Business logic & validation layer over PostgreSQL and ClickHouse repositories."""

    def __init__(
        self,
        *,
        pg_repo: AnalyticsRepository,
        ch_repo: DrilldownRepository,
    ) -> None:
        self._pg_repo = pg_repo
        self._ch_repo = ch_repo

    @staticmethod
    def _validate_date_range(start_date: date, end_date: date) -> None:
        if start_date > end_date:
            raise ApiError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="INVALID_DATE_RANGE",
                message="'from' date must be on or before 'to' date.",
            )
        if (end_date - start_date).days > MAX_RANGE_DAYS:
            raise ApiError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="DATE_RANGE_TOO_LARGE",
                message=f"Date range cannot exceed {MAX_RANGE_DAYS} days.",
            )

    @classmethod
    def _resolve_date_or_range(
        cls,
        *,
        metric_date: date | None,
        start_date: date | None,
        end_date: date | None,
    ) -> tuple[date, date]:
        if start_date is not None or end_date is not None:
            if start_date is None or end_date is None:
                raise ApiError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    code="INVALID_DATE_RANGE",
                    message="Provide both 'from' and 'to' dates, or a single 'date'.",
                )
            cls._validate_date_range(start_date, end_date)
            return start_date, end_date
        if metric_date is not None:
            return metric_date, metric_date
        raise ApiError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_DATE_RANGE",
            message="Provide either 'date' or both 'from' and 'to' dates.",
        )

    async def check_readiness(self) -> ReadinessResponse:
        pg_ok = await self._pg_repo.ping()
        ch_ok = await self._ch_repo.ping()
        if not (pg_ok and ch_ok):
            failing = []
            if not pg_ok:
                failing.append("postgres")
            if not ch_ok:
                failing.append("clickhouse")
            raise ApiError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="DEPENDENCY_UNAVAILABLE",
                message=f"Unhealthy dependencies: {', '.join(failing)}.",
            )
        return ReadinessResponse(status="ok", postgres="ok", clickhouse="ok")

    async def list_devices(self) -> DeviceListResponse:
        items = await self._pg_repo.list_devices()
        return DeviceListResponse(items=items)

    async def get_daily_trends(
        self,
        *,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> DailyTrendsResponse:
        self._validate_date_range(start_date, end_date)
        items = await self._pg_repo.get_daily_trends(start_date, end_date, device_id=device_id)
        return DailyTrendsResponse(
            start_date=start_date,
            end_date=end_date,
            device_id=device_id,
            items=items,
        )

    async def get_category_breakdown(
        self,
        *,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> CategoryBreakdownResponse:
        self._validate_date_range(start_date, end_date)
        items = await self._pg_repo.get_category_breakdown(
            start_date, end_date, device_id=device_id
        )
        total_duration_sec = sum(item.total_duration_sec for item in items)
        return CategoryBreakdownResponse(
            start_date=start_date,
            end_date=end_date,
            device_id=device_id,
            total_duration_sec=total_duration_sec,
            items=items,
        )

    async def get_app_breakdown(
        self,
        *,
        metric_date: date | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        device_id: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AppBreakdownResponse:
        resolved_start, resolved_end = self._resolve_date_or_range(
            metric_date=metric_date,
            start_date=start_date,
            end_date=end_date,
        )
        items, total = await self._pg_repo.get_app_breakdown(
            metric_date=resolved_start,
            end_date=resolved_end,
            device_id=device_id,
            category=category,
            limit=limit,
            offset=offset,
        )
        return AppBreakdownResponse(
            metric_date=resolved_end,
            start_date=resolved_start,
            end_date=resolved_end,
            device_id=device_id,
            category=category,
            total=total,
            limit=limit,
            offset=offset,
            items=items,
        )

    async def get_raw_events(
        self,
        *,
        metric_date: date | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        device_id: str | None = None,
        app_name: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> RawEventDrilldownResponse:
        resolved_start, resolved_end = self._resolve_date_or_range(
            metric_date=metric_date,
            start_date=start_date,
            end_date=end_date,
        )
        items, total = await self._ch_repo.get_raw_events(
            metric_date=resolved_start,
            end_date=resolved_end,
            device_id=device_id,
            app_name=app_name,
            category=category,
            limit=limit,
            offset=offset,
        )
        return RawEventDrilldownResponse(
            metric_date=resolved_end,
            start_date=resolved_start,
            end_date=resolved_end,
            device_id=device_id,
            app_name=app_name,
            category=category,
            total=total,
            limit=limit,
            offset=offset,
            items=items,
        )

    async def list_alerts(
        self,
        *,
        device_id: str | None = None,
        rule_id: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> AlertListResponse:
        items, total = await self._pg_repo.list_alerts(
            device_id=device_id,
            rule_id=rule_id,
            severity=severity,
            limit=limit,
        )
        return AlertListResponse(items=items, total=total)
