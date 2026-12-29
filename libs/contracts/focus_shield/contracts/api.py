from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ErrorDetail(BaseModel):
    """Structured error detail inside the standard API error envelope."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, examples=["INVALID_DATE_RANGE"])
    message: str = Field(
        min_length=1,
        examples=["'from' date must be on or before 'to' date."],
    )


class ErrorEnvelope(BaseModel):
    """Consistent JSON shape returned by all 4xx/5xx API responses (SPEC.md Section 6)."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorDetail


class HealthResponse(BaseModel):
    """Liveness probe response."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(default="ok", examples=["ok"])


class ReadinessResponse(BaseModel):
    """Readiness probe response reflecting PostgreSQL and ClickHouse health."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(examples=["ok"])
    postgres: str = Field(examples=["ok"])
    clickhouse: str = Field(examples=["ok"])


class DeviceItem(BaseModel):
    """Known device metadata for dashboard filter dropdowns."""

    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(examples=["iphone-15-pro"])
    device_name: str = Field(examples=["iPhone 15 Pro"])


class DeviceListResponse(BaseModel):
    """Response payload for GET /v1/devices."""

    model_config = ConfigDict(extra="forbid")

    items: list[DeviceItem] = Field(default_factory=list)


class DailyTrendPoint(BaseModel):
    """Single day data point for the daily screen time line chart."""

    model_config = ConfigDict(extra="forbid")

    metric_date: date = Field(examples=[date(2026, 12, 14)])
    total_duration_sec: int = Field(ge=0, examples=[14520])
    session_count: int = Field(ge=0, examples=[28])
    unique_apps_count: int = Field(ge=0, examples=[7])
    top_category: str = Field(examples=["Social"])
    top_app: str = Field(examples=["Instagram"])


class DailyTrendsResponse(BaseModel):
    """Response payload for GET /v1/trends/daily."""

    model_config = ConfigDict(extra="forbid")

    start_date: date = Field(examples=[date(2026, 12, 12)])
    end_date: date = Field(examples=[date(2026, 12, 14)])
    device_id: str | None = Field(default=None, examples=["iphone-15-pro"])
    items: list[DailyTrendPoint] = Field(default_factory=list)


class CategoryBreakdownItem(BaseModel):
    """Category duration aggregation for the bar chart."""

    model_config = ConfigDict(extra="forbid")

    category: str = Field(examples=["Social"])
    total_duration_sec: int = Field(ge=0, examples=[8400])
    session_count: int = Field(ge=0, examples=[16])
    share_pct: float = Field(ge=0.0, le=100.0, examples=[42.5])


class CategoryBreakdownResponse(BaseModel):
    """Response payload for GET /v1/breakdown/categories."""

    model_config = ConfigDict(extra="forbid")

    start_date: date = Field(examples=[date(2026, 12, 12)])
    end_date: date = Field(examples=[date(2026, 12, 14)])
    device_id: str | None = Field(default=None, examples=["iphone-15-pro"])
    total_duration_sec: int = Field(ge=0, examples=[19765])
    items: list[CategoryBreakdownItem] = Field(default_factory=list)


class AppBreakdownItem(BaseModel):
    """Daily app rollup row served from PostgreSQL daily_app_summary."""

    model_config = ConfigDict(extra="forbid")

    metric_date: date = Field(examples=[date(2026, 12, 14)])
    device_id: str = Field(examples=["iphone-15-pro"])
    device_name: str = Field(examples=["iPhone 15 Pro"])
    source: str = Field(examples=["ios-screentime-mock"])
    app_name: str = Field(examples=["YouTube"])
    category: str = Field(examples=["Entertainment"])
    total_duration_sec: int = Field(ge=0, examples=[4200])
    session_count: int = Field(ge=0, examples=[5])
    avg_session_sec: int = Field(ge=0, examples=[840])
    peak_hour_utc: int = Field(ge=0, le=23, examples=[19])
    sample_title: str = Field(default="", examples=["System Design Deep Dive"])


class AppBreakdownResponse(BaseModel):
    """Response payload for GET /v1/breakdown/apps."""

    model_config = ConfigDict(extra="forbid")

    metric_date: date = Field(examples=[date(2026, 12, 14)])
    start_date: date | None = Field(default=None, examples=[date(2026, 12, 12)])
    end_date: date | None = Field(default=None, examples=[date(2026, 12, 14)])
    device_id: str | None = Field(default=None, examples=["iphone-15-pro"])
    category: str | None = Field(default=None, examples=["Entertainment"])
    total: int = Field(ge=0, examples=[12])
    limit: int = Field(ge=1, examples=[50])
    offset: int = Field(ge=0, examples=[0])
    items: list[AppBreakdownItem] = Field(default_factory=list)


class RawEventDrilldownItem(BaseModel):
    """Individual activity interval served from ClickHouse raw_activity_events FINAL."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_date: date = Field(examples=[date(2026, 12, 14)])
    source: str = Field(examples=["ios-screentime-mock"])
    device_id: str = Field(examples=["iphone-15-pro"])
    device_name: str = Field(examples=["iPhone 15 Pro"])
    app_name: str = Field(examples=["YouTube"])
    title: str = Field(default="", examples=["System Design Deep Dive"])
    category: str = Field(examples=["Entertainment"])
    started_at: datetime
    ended_at: datetime
    duration_sec: int = Field(gt=0, examples=[1470])
    metadata: dict[str, Any] = Field(default_factory=dict)


class RawEventDrilldownResponse(BaseModel):
    """Response payload for GET /v1/drilldown/events."""

    model_config = ConfigDict(extra="forbid")

    metric_date: date = Field(examples=[date(2026, 12, 14)])
    start_date: date | None = Field(default=None, examples=[date(2026, 12, 12)])
    end_date: date | None = Field(default=None, examples=[date(2026, 12, 14)])
    device_id: str | None = Field(default=None, examples=["iphone-15-pro"])
    app_name: str | None = Field(default=None, examples=["YouTube"])
    category: str | None = Field(default=None, examples=["Entertainment"])
    total: int = Field(ge=0, examples=[5])
    limit: int = Field(ge=1, le=200, examples=[50])
    offset: int = Field(ge=0, examples=[0])
    items: list[RawEventDrilldownItem] = Field(default_factory=list)
