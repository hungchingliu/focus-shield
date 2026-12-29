from __future__ import annotations

import json
from datetime import date
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from focus_shield.contracts import (
    AlertRuleId,
    AlertSeverity,
    AppBreakdownItem,
    CategoryBreakdownItem,
    DailyTrendPoint,
    DeviceItem,
    FocusAlertEvent,
)
from focus_shield_api.insights import AlertSummaryRow


class AnalyticsRepository(Protocol):
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...
    async def list_devices(self) -> list[DeviceItem]: ...
    async def get_daily_trends(
        self,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> list[DailyTrendPoint]: ...
    async def get_category_breakdown(
        self,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> list[CategoryBreakdownItem]: ...
    async def get_app_breakdown(
        self,
        metric_date: date,
        end_date: date | None = None,
        device_id: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AppBreakdownItem], int]: ...
    async def list_alerts(
        self,
        *,
        device_id: str | None = None,
        rule_id: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> tuple[list[FocusAlertEvent], int]: ...
    async def get_alert_summary_rows(
        self,
        *,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
        alert_timezone: str = "Asia/Taipei",
    ) -> list[AlertSummaryRow]: ...


_LIST_DEVICES_SQL = text("""
SELECT DISTINCT ON (device_id)
    device_id,
    device_name
FROM daily_device_summary
ORDER BY device_id ASC, metric_date DESC
""")

_DAILY_TRENDS_DEVICE_SQL = text("""
SELECT
    metric_date,
    total_duration_sec,
    session_count,
    unique_apps_count,
    top_category,
    top_app
FROM daily_device_summary
WHERE metric_date BETWEEN :start_date AND :end_date
  AND device_id = :device_id
ORDER BY metric_date ASC
""")

_DAILY_TRENDS_ALL_DEVICES_SQL = text("""
WITH
    daily_totals AS (
        SELECT
            metric_date,
            SUM(total_duration_sec)::BIGINT AS total_duration_sec,
            SUM(session_count)::INTEGER     AS session_count
        FROM daily_device_summary
        WHERE metric_date BETWEEN :start_date AND :end_date
        GROUP BY metric_date
    ),
    daily_apps AS (
        SELECT
            metric_date,
            COUNT(DISTINCT app_name)::INTEGER AS unique_apps_count
        FROM daily_app_summary
        WHERE metric_date BETWEEN :start_date AND :end_date
        GROUP BY metric_date
    ),
    top_cat AS (
        SELECT DISTINCT ON (metric_date)
            metric_date,
            category AS top_category
        FROM (
            SELECT
                metric_date,
                category,
                SUM(total_duration_sec) AS cat_dur
            FROM daily_category_summary
            WHERE metric_date BETWEEN :start_date AND :end_date
            GROUP BY metric_date, category
        ) c
        ORDER BY metric_date, cat_dur DESC, category ASC
    ),
    top_app AS (
        SELECT DISTINCT ON (metric_date)
            metric_date,
            app_name AS top_app
        FROM (
            SELECT
                metric_date,
                app_name,
                SUM(total_duration_sec) AS app_dur
            FROM daily_app_summary
            WHERE metric_date BETWEEN :start_date AND :end_date
            GROUP BY metric_date, app_name
        ) a
        ORDER BY metric_date, app_dur DESC, app_name ASC
    )
SELECT
    d.metric_date,
    d.total_duration_sec,
    d.session_count,
    COALESCE(da.unique_apps_count, 0) AS unique_apps_count,
    COALESCE(tc.top_category, 'Other') AS top_category,
    COALESCE(ta.top_app, '') AS top_app
FROM daily_totals d
LEFT JOIN daily_apps da ON d.metric_date = da.metric_date
LEFT JOIN top_cat tc ON d.metric_date = tc.metric_date
LEFT JOIN top_app ta ON d.metric_date = ta.metric_date
ORDER BY d.metric_date ASC
""")

_CATEGORY_BREAKDOWN_SQL = text("""
SELECT
    category,
    SUM(total_duration_sec)::BIGINT AS total_duration_sec,
    SUM(session_count)::INTEGER     AS session_count
FROM daily_category_summary
WHERE metric_date BETWEEN :start_date AND :end_date
  AND (CAST(:device_id AS TEXT) IS NULL OR device_id = :device_id)
GROUP BY category
ORDER BY total_duration_sec DESC, category ASC
""")

_APP_BREAKDOWN_COUNT_SQL = text("""
SELECT COUNT(*)::INTEGER AS total
FROM daily_app_summary
WHERE metric_date = :metric_date
  AND (CAST(:device_id AS TEXT) IS NULL OR device_id = :device_id)
  AND (CAST(:category AS TEXT) IS NULL OR category = :category)
""")

_APP_BREAKDOWN_ROWS_SQL = text("""
SELECT
    metric_date,
    device_id,
    device_name,
    source,
    app_name,
    category,
    total_duration_sec,
    session_count,
    avg_session_sec,
    peak_hour_utc,
    sample_title
FROM daily_app_summary
WHERE metric_date = :metric_date
  AND (CAST(:device_id AS TEXT) IS NULL OR device_id = :device_id)
  AND (CAST(:category AS TEXT) IS NULL OR category = :category)
ORDER BY total_duration_sec DESC, app_name ASC
LIMIT :limit OFFSET :offset
""")

_APP_BREAKDOWN_RANGE_COUNT_SQL = text("""
SELECT COUNT(*)::INTEGER AS total
FROM (
    SELECT 1
    FROM daily_app_summary
    WHERE metric_date BETWEEN :start_date AND :end_date
      AND (CAST(:device_id AS TEXT) IS NULL OR device_id = :device_id)
      AND (CAST(:category AS TEXT) IS NULL OR category = :category)
    GROUP BY device_id, source, app_name
) grouped
""")

_APP_BREAKDOWN_RANGE_ROWS_SQL = text("""
SELECT
    MAX(metric_date) AS metric_date,
    device_id,
    MAX(device_name) AS device_name,
    source,
    app_name,
    MODE() WITHIN GROUP (ORDER BY category) AS category,
    SUM(total_duration_sec)::BIGINT AS total_duration_sec,
    SUM(session_count)::INTEGER AS session_count,
    (SUM(total_duration_sec) / GREATEST(SUM(session_count), 1))::INTEGER AS avg_session_sec,
    MODE() WITHIN GROUP (ORDER BY peak_hour_utc)::SMALLINT AS peak_hour_utc,
    COALESCE(MAX(NULLIF(sample_title, '')), '') AS sample_title
FROM daily_app_summary
WHERE metric_date BETWEEN :start_date AND :end_date
  AND (CAST(:device_id AS TEXT) IS NULL OR device_id = :device_id)
  AND (CAST(:category AS TEXT) IS NULL OR category = :category)
GROUP BY device_id, source, app_name
ORDER BY total_duration_sec DESC, app_name ASC
LIMIT :limit OFFSET :offset
""")


class PostgresAnalyticsRepository:
    """Async SQLAlchemy 2.0 repository querying PostgreSQL daily summary tables."""

    def __init__(self, dsn: str) -> None:
        self._engine: AsyncEngine = create_async_engine(dsn, pool_pre_ping=True)

    async def ping(self) -> bool:
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def close(self) -> None:
        await self._engine.dispose()

    async def list_devices(self) -> list[DeviceItem]:
        async with self._engine.connect() as conn:
            result = await conn.execute(_LIST_DEVICES_SQL)
            rows = result.mappings().all()
        items = [
            DeviceItem(device_id=str(r["device_id"]), device_name=str(r["device_name"]))
            for r in rows
        ]
        items.sort(key=lambda item: item.device_name.lower())
        return items

    async def get_daily_trends(
        self,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> list[DailyTrendPoint]:
        params: dict[str, Any] = {"start_date": start_date, "end_date": end_date}
        stmt = _DAILY_TRENDS_ALL_DEVICES_SQL
        if device_id is not None:
            stmt = _DAILY_TRENDS_DEVICE_SQL
            params["device_id"] = device_id

        async with self._engine.connect() as conn:
            result = await conn.execute(stmt, params)
            rows = result.mappings().all()

        return [
            DailyTrendPoint(
                metric_date=r["metric_date"],
                total_duration_sec=int(r["total_duration_sec"]),
                session_count=int(r["session_count"]),
                unique_apps_count=int(r["unique_apps_count"]),
                top_category=str(r["top_category"]),
                top_app=str(r["top_app"]),
            )
            for r in rows
        ]

    async def get_category_breakdown(
        self,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
    ) -> list[CategoryBreakdownItem]:
        params: dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
            "device_id": device_id,
        }
        async with self._engine.connect() as conn:
            result = await conn.execute(_CATEGORY_BREAKDOWN_SQL, params)
            rows = result.mappings().all()

        grand_total = sum(int(r["total_duration_sec"]) for r in rows)
        items: list[CategoryBreakdownItem] = []
        for r in rows:
            dur = int(r["total_duration_sec"])
            share = round((dur / grand_total) * 100.0, 2) if grand_total > 0 else 0.0
            items.append(
                CategoryBreakdownItem(
                    category=str(r["category"]),
                    total_duration_sec=dur,
                    session_count=int(r["session_count"]),
                    share_pct=share,
                )
            )
        return items

    async def get_app_breakdown(
        self,
        metric_date: date,
        end_date: date | None = None,
        device_id: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AppBreakdownItem], int]:
        is_range = end_date is not None and end_date != metric_date
        if is_range:
            filter_params: dict[str, Any] = {
                "start_date": metric_date,
                "end_date": end_date,
                "device_id": device_id,
                "category": category,
            }
            count_sql = _APP_BREAKDOWN_RANGE_COUNT_SQL
            rows_sql = _APP_BREAKDOWN_RANGE_ROWS_SQL
        else:
            filter_params = {
                "metric_date": metric_date,
                "device_id": device_id,
                "category": category,
            }
            count_sql = _APP_BREAKDOWN_COUNT_SQL
            rows_sql = _APP_BREAKDOWN_ROWS_SQL
        row_params = {**filter_params, "limit": limit, "offset": offset}

        async with self._engine.connect() as conn:
            total_res = await conn.execute(count_sql, filter_params)
            total = int(total_res.scalar_one())
            rows_res = await conn.execute(rows_sql, row_params)
            rows = rows_res.mappings().all()

        items = [
            AppBreakdownItem(
                metric_date=r["metric_date"],
                device_id=str(r["device_id"]),
                device_name=str(r["device_name"]),
                source=str(r["source"]),
                app_name=str(r["app_name"]),
                category=str(r["category"]),
                total_duration_sec=int(r["total_duration_sec"]),
                session_count=int(r["session_count"]),
                avg_session_sec=int(r["avg_session_sec"]),
                peak_hour_utc=int(r["peak_hour_utc"]),
                sample_title=str(r["sample_title"]),
            )
            for r in rows
        ]
        return items, total

    async def list_alerts(
        self,
        *,
        device_id: str | None = None,
        rule_id: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> tuple[list[FocusAlertEvent], int]:
        filter_params: dict[str, Any] = {
            "device_id": device_id,
            "rule_id": rule_id,
            "severity": severity,
        }
        row_params = {**filter_params, "limit": limit}
        count_sql = text("""
            SELECT COUNT(*)::INTEGER
            FROM focus_alerts
            WHERE (CAST(:device_id AS TEXT) IS NULL OR device_id = CAST(:device_id AS TEXT))
              AND (CAST(:rule_id AS TEXT) IS NULL OR rule_id = CAST(:rule_id AS TEXT))
              AND (CAST(:severity AS TEXT) IS NULL OR severity = CAST(:severity AS TEXT))
        """)
        rows_sql = text("""
            SELECT
                alert_id,
                rule_id,
                severity,
                device_id,
                device_name,
                source,
                title,
                message,
                window_sec,
                observed_value,
                threshold_value,
                triggered_at,
                metadata_json
            FROM focus_alerts
            WHERE (CAST(:device_id AS TEXT) IS NULL OR device_id = CAST(:device_id AS TEXT))
              AND (CAST(:rule_id AS TEXT) IS NULL OR rule_id = CAST(:rule_id AS TEXT))
              AND (CAST(:severity AS TEXT) IS NULL OR severity = CAST(:severity AS TEXT))
            ORDER BY triggered_at DESC
            LIMIT :limit
        """)
        try:
            async with self._engine.connect() as conn:
                total_res = await conn.execute(count_sql, filter_params)
                total = int(total_res.scalar_one())
                rows_res = await conn.execute(rows_sql, row_params)
                rows = rows_res.mappings().all()
        except ProgrammingError:
            # Table may not exist yet before stream-worker runs its first schema ensure
            return [], 0

        items: list[FocusAlertEvent] = []
        for r in rows:
            raw_meta = r["metadata_json"]
            meta: dict[str, Any]
            if isinstance(raw_meta, dict):
                meta = raw_meta
            elif isinstance(raw_meta, str):
                meta = json.loads(raw_meta)
            else:
                meta = {}
            items.append(
                FocusAlertEvent(
                    alert_id=UUID(str(r["alert_id"])),
                    rule_id=AlertRuleId(str(r["rule_id"])),
                    severity=AlertSeverity(str(r["severity"])),
                    device_id=str(r["device_id"]),
                    device_name=str(r["device_name"]),
                    source=str(r["source"]),
                    title=str(r["title"]),
                    message=str(r["message"]),
                    window_sec=int(r["window_sec"]),
                    observed_value=float(r["observed_value"]),
                    threshold_value=float(r["threshold_value"]),
                    triggered_at=r["triggered_at"],
                    metadata=meta,
                )
            )
        return items, total

    async def get_alert_summary_rows(
        self,
        *,
        start_date: date,
        end_date: date,
        device_id: str | None = None,
        alert_timezone: str = "Asia/Taipei",
    ) -> list[AlertSummaryRow]:
        """Return merged daily alert summaries (Gold daily_alert_summary + live focus_alerts)."""
        params: dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
            "device_id": device_id,
            "alert_timezone": alert_timezone,
        }
        gold_sql = text("""
            SELECT
                metric_date,
                device_id,
                device_name,
                rule_id,
                severity,
                alert_count,
                avg_observed_value,
                max_observed_value,
                peak_hour_local,
                top_app
            FROM daily_alert_summary
            WHERE metric_date BETWEEN :start_date AND :end_date
              AND (CAST(:device_id AS TEXT) IS NULL OR device_id = CAST(:device_id AS TEXT))
            ORDER BY metric_date ASC
        """)
        live_sql = text("""
            WITH scoped AS (
                SELECT
                    (triggered_at AT TIME ZONE :alert_timezone)::date AS metric_date,
                    device_id,
                    device_name,
                    rule_id,
                    severity,
                    observed_value,
                    EXTRACT(HOUR FROM triggered_at AT TIME ZONE :alert_timezone)::smallint
                        AS local_hour,
                    COALESCE(
                        NULLIF(metadata_json->>'last_app', ''),
                        NULLIF(metadata_json->>'app_name', ''),
                        ''
                    ) AS app_hint
                FROM focus_alerts
                WHERE (triggered_at AT TIME ZONE :alert_timezone)::date
                      BETWEEN :start_date AND :end_date
                  AND (CAST(:device_id AS TEXT) IS NULL OR device_id = CAST(:device_id AS TEXT))
            )
            SELECT
                metric_date,
                device_id,
                MAX(device_name) AS device_name,
                rule_id,
                severity,
                COUNT(*)::integer AS alert_count,
                AVG(observed_value)::double precision AS avg_observed_value,
                MAX(observed_value)::double precision AS max_observed_value,
                MODE() WITHIN GROUP (ORDER BY local_hour)::smallint AS peak_hour_local,
                COALESCE(MODE() WITHIN GROUP (ORDER BY NULLIF(app_hint, '')), '') AS top_app
            FROM scoped
            GROUP BY metric_date, device_id, rule_id, severity
            ORDER BY metric_date ASC
        """)

        def _to_rows(raw_rows: Any) -> list[AlertSummaryRow]:
            return [
                AlertSummaryRow(
                    metric_date=r["metric_date"],
                    device_id=str(r["device_id"]),
                    device_name=str(r["device_name"]),
                    rule_id=str(r["rule_id"]),
                    severity=str(r["severity"]),
                    alert_count=int(r["alert_count"]),
                    avg_observed_value=float(r["avg_observed_value"]),
                    max_observed_value=float(r["max_observed_value"]),
                    peak_hour_local=int(r["peak_hour_local"]),
                    top_app=str(r["top_app"] or ""),
                )
                for r in raw_rows
            ]

        gold_rows: list[AlertSummaryRow] = []
        live_rows: list[AlertSummaryRow] = []

        try:
            async with self._engine.connect() as conn:
                gold_res = await conn.execute(gold_sql, params)
                gold_rows = _to_rows(gold_res.mappings().all())
        except ProgrammingError:
            gold_rows = []

        try:
            async with self._engine.connect() as conn:
                live_res = await conn.execute(live_sql, params)
                live_rows = _to_rows(live_res.mappings().all())
        except ProgrammingError:
            live_rows = []

        # Live focus_alerts supersedes rolled-up dates within the 7-day retention window,
        # while daily_alert_summary preserves older history beyond 7 days.
        live_dates = {r.metric_date for r in live_rows}
        merged = [r for r in gold_rows if r.metric_date not in live_dates] + live_rows
        merged.sort(key=lambda r: (r.metric_date, r.device_id, r.rule_id, r.severity))
        return merged
