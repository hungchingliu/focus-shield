from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST

from focus_shield.contracts import (
    AppBreakdownResponse,
    CategoryBreakdownResponse,
    DailyTrendsResponse,
    DeviceListResponse,
    ErrorEnvelope,
    HealthResponse,
    RawEventDrilldownResponse,
    ReadinessResponse,
)
from focus_shield_api.config import ApiSettings
from focus_shield_api.errors import register_exception_handlers
from focus_shield_api.logging import configure_logging
from focus_shield_api.metrics import ApiMetrics
from focus_shield_api.repositories import (
    AnalyticsRepository,
    ClickHouseDrilldownRepository,
    DrilldownRepository,
    PostgresAnalyticsRepository,
)
from focus_shield_api.service import AnalyticsService

OPENAPI_TAGS = [
    {
        "name": "Operations",
        "description": "Liveness, dependency readiness, and Prometheus telemetry endpoints.",
    },
    {
        "name": "Analytics (PostgreSQL)",
        "description": (
            "Fast indexed Screen Time rollups populated daily by the Airflow OLAP pipeline."
        ),
    },
    {
        "name": "Drill-down (ClickHouse)",
        "description": (
            "Partition-pruned raw activity interval sessions queried with FINAL deduplication."
        ),
    },
]

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorEnvelope, "description": "Invalid business query parameters."},
    422: {"model": ErrorEnvelope, "description": "Request parameter validation failed."},
}


def create_app(
    *,
    settings: ApiSettings | None = None,
    pg_repo: AnalyticsRepository | None = None,
    ch_repo: DrilldownRepository | None = None,
    metrics: ApiMetrics | None = None,
) -> FastAPI:
    cfg = settings or ApiSettings()
    logger = configure_logging(cfg.service_name)
    api_metrics = metrics or ApiMetrics()

    owns_pg = pg_repo is None
    owns_ch = ch_repo is None
    resolved_pg: AnalyticsRepository = pg_repo or PostgresAnalyticsRepository(
        cfg.postgres_async_dsn
    )
    resolved_ch: DrilldownRepository = ch_repo or ClickHouseDrilldownRepository(
        host=cfg.clickhouse_host,
        port=cfg.clickhouse_port,
        username=cfg.clickhouse_user,
        password=cfg.clickhouse_password,
        database=cfg.clickhouse_database,
    )
    service = AnalyticsService(pg_repo=resolved_pg, ch_repo=resolved_ch)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info("api_starting", port=cfg.api_port)
        try:
            yield
        finally:
            if owns_pg:
                await resolved_pg.close()
            if owns_ch:
                await resolved_ch.close()
            logger.info("api_stopped")

    app = FastAPI(
        title="FocusShield Screen Time DataHub API",
        version="0.1.0",
        description=(
            "Hybrid analytical REST API serving daily Screen Time rollups from **PostgreSQL** "
            "and raw interval drill-down sessions from **ClickHouse** (`FINAL`)."
        ),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["*"],
    )

    register_exception_handlers(app, logger)

    @app.middleware("http")
    async def observe_requests(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - started

        route = request.scope.get("route")
        path_template = getattr(route, "path", request.url.path)
        method = request.method
        status_code = str(response.status_code)

        api_metrics.requests_total.labels(
            method=method,
            path=path_template,
            status_code=status_code,
        ).inc()
        api_metrics.request_duration_seconds.labels(
            method=method,
            path=path_template,
        ).observe(elapsed)

        if path_template != "/metrics":
            logger.info(
                "http_request_completed",
                method=method,
                path=path_template,
                status_code=response.status_code,
                duration_ms=round(elapsed * 1000, 2),
            )
        return response

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["Operations"],
        summary="Liveness probe",
    )
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get(
        "/ready",
        response_model=ReadinessResponse,
        tags=["Operations"],
        summary="Readiness probe",
        description="Verifies live connectivity to both PostgreSQL and ClickHouse.",
        responses={503: {"model": ErrorEnvelope, "description": "Dependency unavailable."}},
    )
    async def ready() -> ReadinessResponse:
        return await service.check_readiness()

    @app.get(
        "/metrics",
        tags=["Operations"],
        summary="Prometheus metrics",
        description="Exposes Prometheus exposition metrics (`focus_shield_api_*`).",
    )
    async def prometheus_metrics() -> Response:
        return Response(content=api_metrics.render(), media_type=CONTENT_TYPE_LATEST)

    @app.get(
        "/v1/devices",
        response_model=DeviceListResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="List known devices",
        description="Returns distinct devices available in daily PostgreSQL rollups.",
    )
    async def list_devices() -> DeviceListResponse:
        return await service.list_devices()

    @app.get(
        "/v1/trends/daily",
        response_model=DailyTrendsResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="Daily screen time trends",
        description=(
            "Returns daily total screen time, session count, unique apps, and top "
            "category/app for the Line Chart widget."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_daily_trends(
        from_date: Annotated[
            date,
            Query(
                alias="from",
                description="Inclusive start date (UTC, YYYY-MM-DD).",
                examples=["2026-12-12"],
            ),
        ],
        to_date: Annotated[
            date,
            Query(
                alias="to",
                description="Inclusive end date (UTC, YYYY-MM-DD).",
                examples=["2026-12-14"],
            ),
        ],
        device_id: Annotated[
            str | None,
            Query(
                description="Optional device filter (omit for all devices).",
                examples=["iphone-15-pro"],
            ),
        ] = None,
    ) -> DailyTrendsResponse:
        return await service.get_daily_trends(
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
        )

    @app.get(
        "/v1/breakdown/categories",
        response_model=CategoryBreakdownResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="Category screen time breakdown",
        description=(
            "Aggregates screen time and share percentage by category across the selected "
            "date range for the Bar Chart widget."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_category_breakdown(
        from_date: Annotated[
            date,
            Query(
                alias="from",
                description="Inclusive start date (UTC, YYYY-MM-DD).",
                examples=["2026-12-12"],
            ),
        ],
        to_date: Annotated[
            date,
            Query(
                alias="to",
                description="Inclusive end date (UTC, YYYY-MM-DD).",
                examples=["2026-12-14"],
            ),
        ],
        device_id: Annotated[
            str | None,
            Query(
                description="Optional device filter (omit for all devices).",
                examples=["iphone-15-pro"],
            ),
        ] = None,
    ) -> CategoryBreakdownResponse:
        return await service.get_category_breakdown(
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
        )

    @app.get(
        "/v1/breakdown/apps",
        response_model=AppBreakdownResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="Daily app summary breakdown",
        description=(
            "Returns paginated daily app/activity rollups from PostgreSQL for the "
            "Drill-down Table widget."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_app_breakdown(
        metric_date: Annotated[
            date,
            Query(
                alias="date",
                description="Target UTC date (YYYY-MM-DD).",
                examples=["2026-12-14"],
            ),
        ],
        device_id: Annotated[
            str | None,
            Query(description="Optional device filter.", examples=["iphone-15-pro"]),
        ] = None,
        category: Annotated[
            str | None,
            Query(description="Optional category filter.", examples=["Social"]),
        ] = None,
        limit: Annotated[
            int,
            Query(ge=1, le=200, description="Maximum rows to return."),
        ] = 50,
        offset: Annotated[
            int,
            Query(ge=0, description="Pagination offset."),
        ] = 0,
    ) -> AppBreakdownResponse:
        return await service.get_app_breakdown(
            metric_date=metric_date,
            device_id=device_id,
            category=category,
            limit=limit,
            offset=offset,
        )

    @app.get(
        "/v1/drilldown/events",
        response_model=RawEventDrilldownResponse,
        tags=["Drill-down (ClickHouse)"],
        summary="Raw activity interval drill-down",
        description=(
            "Queries ClickHouse `raw_activity_events FINAL` (partition-pruned by "
            "`event_date`) to inspect individual activity intervals for the Raw Session Drawer."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_raw_events(
        metric_date: Annotated[
            date,
            Query(
                alias="date",
                description="Target UTC date (YYYY-MM-DD).",
                examples=["2026-12-14"],
            ),
        ],
        device_id: Annotated[
            str | None,
            Query(description="Optional device filter.", examples=["iphone-15-pro"]),
        ] = None,
        app_name: Annotated[
            str | None,
            Query(description="Optional app name filter.", examples=["YouTube"]),
        ] = None,
        category: Annotated[
            str | None,
            Query(description="Optional category filter.", examples=["Entertainment"]),
        ] = None,
        limit: Annotated[
            int,
            Query(ge=1, le=200, description="Maximum raw sessions to return (max 200)."),
        ] = 50,
        offset: Annotated[
            int,
            Query(ge=0, description="Pagination offset."),
        ] = 0,
    ) -> RawEventDrilldownResponse:
        return await service.get_raw_events(
            metric_date=metric_date,
            device_id=device_id,
            app_name=app_name,
            category=category,
            limit=limit,
            offset=offset,
        )

    return app
