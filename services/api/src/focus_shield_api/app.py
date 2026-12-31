from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST

from focus_shield.contracts import (
    AlertListResponse,
    AlertTrendsResponse,
    AppBreakdownResponse,
    CategoryBreakdownResponse,
    DailyTrendsResponse,
    DeviceListResponse,
    ErrorEnvelope,
    FocusInsightsResponse,
    HealthResponse,
    RawEventDrilldownResponse,
    ReadinessResponse,
)
from focus_shield_api.alert_stream import AlertStreamSubscriber, KafkaAlertStreamSubscriber
from focus_shield_api.config import ApiMode, ApiSettings
from focus_shield_api.errors import register_exception_handlers
from focus_shield_api.ingest import (
    EventStreamProducer,
    KafkaEventProducer,
    build_ingest_router,
)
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
    {
        "name": "Live Alerts (Hot Path)",
        "description": (
            "Read-only alert history and real-time Server-Sent Events (SSE) emitted by the "
            "Redpanda/Kafka stream alert engine."
        ),
    },
    {
        "name": "Ingest (Private Plane)",
        "description": (
            "Authenticated event ingestion into Redpanda/Kafka (blocked with HTTP 403 on the "
            "read-only App Plane Nginx)."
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
    event_producer: EventStreamProducer | None = None,
    alert_subscriber: AlertStreamSubscriber | None = None,
    metrics: ApiMetrics | None = None,
) -> FastAPI:
    cfg = settings or ApiSettings()
    logger = configure_logging(cfg.service_name)
    api_metrics = metrics or ApiMetrics()

    enable_query = cfg.api_mode in {ApiMode.ALL, ApiMode.QUERY}
    enable_ingest = cfg.api_mode in {ApiMode.ALL, ApiMode.INGEST}

    owns_pg = enable_query and pg_repo is None
    owns_ch = enable_query and ch_repo is None
    resolved_pg: AnalyticsRepository | None = (
        pg_repo or PostgresAnalyticsRepository(cfg.postgres_async_dsn)
        if enable_query
        else None
    )
    resolved_ch: DrilldownRepository | None = (
        ch_repo
        or ClickHouseDrilldownRepository(
            host=cfg.clickhouse_host,
            port=cfg.clickhouse_port,
            username=cfg.clickhouse_user,
            password=cfg.clickhouse_password,
            database=cfg.clickhouse_database,
            display_timezone=cfg.display_timezone,
        )
        if enable_query
        else None
    )
    service: AnalyticsService | None = (
        AnalyticsService(pg_repo=resolved_pg, ch_repo=resolved_ch)
        if enable_query and resolved_pg is not None and resolved_ch is not None
        else None
    )

    owns_producer = enable_ingest and event_producer is None
    resolved_producer: EventStreamProducer | None = (
        event_producer
        or KafkaEventProducer(
            bootstrap_servers=cfg.kafka_bootstrap_servers,
            topic=cfg.kafka_events_topic,
        )
        if enable_ingest
        else None
    )
    resolved_subscriber: AlertStreamSubscriber | None = (
        alert_subscriber
        or KafkaAlertStreamSubscriber(
            bootstrap_servers=cfg.kafka_bootstrap_servers,
            topic=cfg.kafka_alerts_topic,
            heartbeat_sec=cfg.sse_heartbeat_sec,
            logger=logger,
        )
        if enable_query
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info("api_starting", port=cfg.api_port, api_mode=cfg.api_mode.value)
        if owns_producer and resolved_producer is not None and cfg.kafka_bootstrap_servers:
            try:
                await resolved_producer.start()
            except Exception as exc:
                logger.warning("kafka_producer_startup_deferred", error=str(exc))
        try:
            yield
        finally:
            if owns_producer and resolved_producer is not None:
                await resolved_producer.stop()
            if owns_pg and resolved_pg is not None:
                await resolved_pg.close()
            if owns_ch and resolved_ch is not None:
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
        description="Verifies live connectivity to configured datastores.",
        responses={503: {"model": ErrorEnvelope, "description": "Dependency unavailable."}},
    )
    async def ready() -> ReadinessResponse:
        if service is None:
            return ReadinessResponse(status="ok", postgres="skipped", clickhouse="skipped")
        return await service.check_readiness()

    @app.get(
        "/metrics",
        tags=["Operations"],
        summary="Prometheus metrics",
        description="Exposes Prometheus exposition metrics (`focus_shield_api_*`).",
    )
    async def prometheus_metrics() -> Response:
        return Response(content=api_metrics.render(), media_type=CONTENT_TYPE_LATEST)

    if enable_ingest and resolved_producer is not None:
        app.include_router(
            build_ingest_router(
                settings=cfg,
                producer=resolved_producer,
                logger=logger,
            )
        )

    if not enable_query or service is None or resolved_subscriber is None:
        return app

    active_service = service
    active_subscriber = resolved_subscriber

    @app.get(
        "/v1/devices",
        response_model=DeviceListResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="List known devices",
        description="Returns distinct devices available in daily PostgreSQL rollups.",
    )
    async def list_devices() -> DeviceListResponse:
        return await active_service.list_devices()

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
        return await active_service.get_daily_trends(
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
        return await active_service.get_category_breakdown(
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
        )

    @app.get(
        "/v1/breakdown/apps",
        response_model=AppBreakdownResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="App summary breakdown (daily or date range)",
        description=(
            "Returns paginated app/activity rollups from PostgreSQL for a single `date` "
            "or aggregated across an inclusive `from`..`to` range."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_app_breakdown(
        metric_date: Annotated[
            date | None,
            Query(
                alias="date",
                description="Target UTC date (YYYY-MM-DD). Omit when using from/to.",
                examples=["2026-12-14"],
            ),
        ] = None,
        from_date: Annotated[
            date | None,
            Query(
                alias="from",
                description="Inclusive start date (UTC, YYYY-MM-DD) for range aggregation.",
                examples=["2026-12-12"],
            ),
        ] = None,
        to_date: Annotated[
            date | None,
            Query(
                alias="to",
                description="Inclusive end date (UTC, YYYY-MM-DD) for range aggregation.",
                examples=["2026-12-14"],
            ),
        ] = None,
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
        return await active_service.get_app_breakdown(
            metric_date=metric_date,
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
            category=category,
            limit=limit,
            offset=offset,
        )

    @app.get(
        "/v1/drilldown/events",
        response_model=RawEventDrilldownResponse,
        tags=["Drill-down (ClickHouse)"],
        summary="Raw activity interval drill-down (daily or date range)",
        description=(
            "Queries ClickHouse `raw_activity_events FINAL` (partition-pruned by "
            "`event_date`) for a single `date` or inclusive `from`..`to` range."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_raw_events(
        metric_date: Annotated[
            date | None,
            Query(
                alias="date",
                description="Target UTC date (YYYY-MM-DD). Omit when using from/to.",
                examples=["2026-12-14"],
            ),
        ] = None,
        from_date: Annotated[
            date | None,
            Query(
                alias="from",
                description="Inclusive start date (UTC, YYYY-MM-DD) for range drill-down.",
                examples=["2026-12-12"],
            ),
        ] = None,
        to_date: Annotated[
            date | None,
            Query(
                alias="to",
                description="Inclusive end date (UTC, YYYY-MM-DD) for range drill-down.",
                examples=["2026-12-14"],
            ),
        ] = None,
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
        return await active_service.get_raw_events(
            metric_date=metric_date,
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
            app_name=app_name,
            category=category,
            limit=limit,
            offset=offset,
        )

    @app.get(
        "/v1/alerts",
        response_model=AlertListResponse,
        tags=["Live Alerts (Hot Path)"],
        summary="Recent real-time behavioral alerts",
        description=(
            "Returns persisted real-time alerts emitted by the Redpanda/Kafka stream alert engine."
        ),
    )
    async def get_alerts(
        device_id: Annotated[str | None, Query(description="Optional device filter.")] = None,
        rule_id: Annotated[str | None, Query(description="Optional rule_id filter.")] = None,
        severity: Annotated[str | None, Query(description="Optional severity filter.")] = None,
        limit: Annotated[int, Query(ge=1, le=200, description="Max alerts to return.")] = 20,
    ) -> AlertListResponse:
        return await active_service.list_alerts(
            device_id=device_id,
            rule_id=rule_id,
            severity=severity,
            limit=limit,
        )

    @app.get(
        "/v1/alerts/trends",
        response_model=AlertTrendsResponse,
        tags=["Live Alerts (Hot Path)"],
        summary="Daily alert trends & per-rule breakdown",
        description=(
            "Combines long-term Gold `daily_alert_summary` rows with live `focus_alerts` "
            "to serve zero-filled multi-series daily alert trends and period deltas."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_alert_trends(
        from_date: Annotated[
            date,
            Query(alias="from", description="Inclusive start date (YYYY-MM-DD)."),
        ],
        to_date: Annotated[
            date,
            Query(alias="to", description="Inclusive end date (YYYY-MM-DD)."),
        ],
        device_id: Annotated[
            str | None,
            Query(description="Optional device filter."),
        ] = None,
    ) -> AlertTrendsResponse:
        return await active_service.get_alert_trends(
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
        )

    @app.get(
        "/v1/insights/summary",
        response_model=FocusInsightsResponse,
        tags=["Analytics (PostgreSQL)"],
        summary="Focus Health Score & mitigation playbook",
        description=(
            "Computes a transparent Focus Health Score (0-100) and evidence-backed "
            "mitigation steps from daily screen time rollups and behavioral alert patterns."
        ),
        responses=ERROR_RESPONSES,
    )
    async def get_focus_insights(
        from_date: Annotated[
            date,
            Query(alias="from", description="Inclusive start date (YYYY-MM-DD)."),
        ],
        to_date: Annotated[
            date,
            Query(alias="to", description="Inclusive end date (YYYY-MM-DD)."),
        ],
        device_id: Annotated[
            str | None,
            Query(description="Optional device filter."),
        ] = None,
    ) -> FocusInsightsResponse:
        return await active_service.get_focus_insights(
            start_date=from_date,
            end_date=to_date,
            device_id=device_id,
        )

    @app.get(
        "/v1/stream/alerts",
        tags=["Live Alerts (Hot Path)"],
        summary="Live alert stream (Server-Sent Events)",
        description=(
            "Read-only `text/event-stream` endpoint pushing live `FocusAlertEvent` updates "
            "as soon as they are emitted to Redpanda topic `focus_shield.alerts`."
        ),
    )
    async def stream_alerts(request: Request) -> StreamingResponse:
        return StreamingResponse(
            active_subscriber.subscribe(request),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app
