from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any, Protocol

import clickhouse_connect
import psycopg2
import structlog

from focus_shield_airflow.config import RollupSettings
from focus_shield_airflow.logging import configure_logging
from focus_shield_airflow.sql import (
    CLICKHOUSE_APP_ROLLUP_SQL,
    CLICKHOUSE_CATEGORY_ROLLUP_SQL,
    CLICKHOUSE_DEVICE_ROLLUP_SQL,
    CLICKHOUSE_DISCOVER_DATES_SQL,
    POSTGRES_CHECK_ALERTS_TABLE_SQL,
    POSTGRES_COUNT_RAW_ALERTS_FOR_DATE_SQL,
    POSTGRES_DELETE_ALERT_SUMMARY_DATE_SQL,
    POSTGRES_DELETE_APP_DATE_SQL,
    POSTGRES_DELETE_CATEGORY_DATE_SQL,
    POSTGRES_DELETE_DEVICE_DATE_SQL,
    POSTGRES_ENSURE_DAILY_ALERT_SUMMARY_SQL,
    POSTGRES_PRUNE_STALE_ALERTS_SQL,
    POSTGRES_QUALITY_CHECK_SQL,
    POSTGRES_ROLLUP_ALERTS_DATE_SQL,
    POSTGRES_UPSERT_APP_SQL,
    POSTGRES_UPSERT_CATEGORY_SQL,
    POSTGRES_UPSERT_DEVICE_SQL,
)

MAX_ROLLUP_DAYS = 365
MAX_ALERT_RETENTION_DAYS = 3650


class RollupQualityError(RuntimeError):
    """Raised when daily PostgreSQL rollup reconciliation checks fail."""


class ClickHouseResultLike(Protocol):
    column_names: Sequence[str]
    result_rows: Sequence[Sequence[Any]]


class ClickHouseQueryClient(Protocol):
    def query(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
    ) -> ClickHouseResultLike: ...


class PostgresCursorLike(Protocol):
    def execute(self, query: str, params: Mapping[str, Any] | None = None) -> Any: ...
    def executemany(self, query: str, vars_list: Iterable[Mapping[str, Any]]) -> Any: ...
    def fetchone(self) -> tuple[Any, ...] | None: ...
    def __enter__(self) -> PostgresCursorLike: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any: ...


class PostgresConnectionLike(Protocol):
    def cursor(self) -> PostgresCursorLike: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


def _rows_to_dicts(result: ClickHouseResultLike) -> list[dict[str, Any]]:
    columns = list(result.column_names)
    rows: list[dict[str, Any]] = []
    for raw_row in result.result_rows:
        row_dict: dict[str, Any] = {}
        for col, value in zip(columns, raw_row, strict=True):
            is_plain_int = isinstance(value, int) and not isinstance(value, bool)
            row_dict[col] = int(value) if is_plain_int else value
        rows.append(row_dict)
    return rows


def build_clickhouse_client(settings: RollupSettings) -> Any:
    return clickhouse_connect.get_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password,
        database=settings.clickhouse_database,
    )


def build_postgres_connection(settings: RollupSettings) -> Any:
    return psycopg2.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        user=settings.postgres_user,
        password=settings.postgres_password,
        dbname=settings.postgres_db,
    )


def _clean_str(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    return ""


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def discover_dirty_dates(
    ch_client: ClickHouseQueryClient,
    *,
    lookback_hours: int = 24,
    rollup_timezone: str = "Asia/Taipei",
    logger: structlog.stdlib.BoundLogger | None = None,
) -> list[str]:
    """Return sorted local-TZ metric_date values ingested into ClickHouse within lookback_hours."""
    if lookback_hours < 1 or lookback_hours > 8760:
        raise ValueError(f"lookback_hours must be between 1 and 8760 (got {lookback_hours})")
    log = logger or configure_logging()
    result = ch_client.query(
        CLICKHOUSE_DISCOVER_DATES_SQL,
        parameters={"lookback_hours": lookback_hours, "rollup_timezone": rollup_timezone},
    )
    dates = sorted({str(row[0]) for row in result.result_rows if row and row[0]})
    log.info(
        "clickhouse_dirty_dates_discovered",
        lookback_hours=lookback_hours,
        rollup_timezone=rollup_timezone,
        dates_count=len(dates),
        dates=dates,
    )
    return dates


def resolve_target_dates(
    conf: Mapping[str, Any] | None,
    default_ds: str,
    ch_client: ClickHouseQueryClient | None = None,
    *,
    rollup_timezone: str = "Asia/Taipei",
    logger: structlog.stdlib.BoundLogger | None = None,
) -> list[str]:
    """Resolve DAG run configuration into an ordered list of target ISO calendar dates.

    Explicit manual parameters (`start_date`, `days`, `metric_date`) always take precedence
    over `auto_discover` so ad-hoc backfills work even when `auto_discover` defaults to True.
    """
    log = logger or configure_logging()
    cfg = conf or {}

    start_raw = _clean_str(cfg.get("start_date"))
    end_raw = _clean_str(cfg.get("end_date"))
    metric_raw = _clean_str(cfg.get("metric_date"))
    raw_days = cfg.get("days")

    if start_raw:
        start = date.fromisoformat(start_raw)
        end = date.fromisoformat(end_raw or default_ds)
        if start > end:
            raise ValueError(
                f"start_date ({start.isoformat()}) must be <= end_date ({end.isoformat()})"
            )
        span = (end - start).days + 1
        if span > MAX_ROLLUP_DAYS:
            raise ValueError(
                f"Date range spans {span} days, exceeding limit of {MAX_ROLLUP_DAYS} days"
            )
        return [(start + timedelta(days=offset)).isoformat() for offset in range(span)]

    if raw_days not in (None, ""):
        days = int(raw_days)
        if days < 1 or days > MAX_ROLLUP_DAYS:
            raise ValueError(f"days must be between 1 and {MAX_ROLLUP_DAYS} (got {days})")
        anchor = date.fromisoformat(end_raw or metric_raw or default_ds)
        first = anchor - timedelta(days=days - 1)
        return [(first + timedelta(days=offset)).isoformat() for offset in range(days)]

    if metric_raw:
        return [date.fromisoformat(metric_raw).isoformat()]

    if _parse_bool(cfg.get("auto_discover")):
        if ch_client is None:
            raise ValueError("ClickHouse client is required when auto_discover is enabled")
        raw_lookback = cfg.get("lookback_hours", 48)
        lookback_hours = 48 if raw_lookback in (None, "") else int(raw_lookback)
        discovered = discover_dirty_dates(
            ch_client,
            lookback_hours=lookback_hours,
            rollup_timezone=rollup_timezone,
            logger=log,
        )
        if discovered:
            return discovered
        log.warning(
            "rollup_auto_discover_empty_fallback",
            lookback_hours=lookback_hours,
            fallback_date=default_ds,
        )
        return [date.fromisoformat(default_ds).isoformat()]

    return [date.fromisoformat(default_ds).isoformat()]


def rollup_dates_to_postgres(
    metric_dates: Sequence[str],
    ch_client: ClickHouseQueryClient,
    pg_conn: PostgresConnectionLike,
    *,
    rollup_timezone: str = "Asia/Taipei",
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, dict[str, int]]:
    """Extract and atomically overwrite daily summaries for every date in metric_dates."""
    log = logger or configure_logging()
    results: dict[str, dict[str, int]] = {}
    for metric_date in metric_dates:
        payload = extract_clickhouse_rollups(
            metric_date,
            ch_client,
            rollup_timezone=rollup_timezone,
            logger=log,
        )
        results[metric_date] = upsert_postgres_summaries(payload, pg_conn, logger=log)
    log.info(
        "batch_rollup_completed",
        dates_count=len(metric_dates),
        rollup_timezone=rollup_timezone,
        start_date=metric_dates[0] if metric_dates else "",
        end_date=metric_dates[-1] if metric_dates else "",
    )
    return results


def verify_rollup_quality_for_dates(
    metric_dates: Sequence[str],
    pg_conn: PostgresConnectionLike,
    *,
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, dict[str, int]]:
    """Run cross-table reconciliation quality checks for every date in metric_dates."""
    log = logger or configure_logging()
    results: dict[str, dict[str, int]] = {}
    for metric_date in metric_dates:
        results[metric_date] = verify_rollup_quality(metric_date, pg_conn, logger=log)
    log.info(
        "batch_rollup_quality_verified",
        dates_count=len(metric_dates),
    )
    return results


def extract_clickhouse_rollups(
    metric_date: str,
    ch_client: ClickHouseQueryClient,
    *,
    rollup_timezone: str = "Asia/Taipei",
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, Any]:
    """Extract deduplicated (FINAL) device, category, and app rollups for local metric_date."""
    log = logger or configure_logging()
    params = {"metric_date": metric_date, "rollup_timezone": rollup_timezone}

    device_rows = _rows_to_dicts(ch_client.query(CLICKHOUSE_DEVICE_ROLLUP_SQL, parameters=params))
    category_rows = _rows_to_dicts(
        ch_client.query(CLICKHOUSE_CATEGORY_ROLLUP_SQL, parameters=params)
    )
    app_rows = _rows_to_dicts(ch_client.query(CLICKHOUSE_APP_ROLLUP_SQL, parameters=params))

    log.info(
        "clickhouse_rollups_extracted",
        metric_date=metric_date,
        device_rows=len(device_rows),
        category_rows=len(category_rows),
        app_rows=len(app_rows),
    )
    return {
        "metric_date": metric_date,
        "device_rows": device_rows,
        "category_rows": category_rows,
        "app_rows": app_rows,
    }


def upsert_postgres_summaries(
    payload: Mapping[str, Any],
    pg_conn: PostgresConnectionLike,
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, int]:
    """Atomically overwrite (delete-write) all three summary tables for metric_date."""
    log = logger or configure_logging()
    metric_date = str(payload["metric_date"])
    device_rows: list[dict[str, Any]] = list(payload.get("device_rows", []))
    category_rows: list[dict[str, Any]] = list(payload.get("category_rows", []))
    app_rows: list[dict[str, Any]] = list(payload.get("app_rows", []))

    try:
        with pg_conn.cursor() as cur:
            params = {"metric_date": metric_date}
            cur.execute(POSTGRES_DELETE_DEVICE_DATE_SQL, params)
            cur.execute(POSTGRES_DELETE_CATEGORY_DATE_SQL, params)
            cur.execute(POSTGRES_DELETE_APP_DATE_SQL, params)
            if device_rows:
                cur.executemany(POSTGRES_UPSERT_DEVICE_SQL, device_rows)
            if category_rows:
                cur.executemany(POSTGRES_UPSERT_CATEGORY_SQL, category_rows)
            if app_rows:
                cur.executemany(POSTGRES_UPSERT_APP_SQL, app_rows)
        pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        log.exception("postgres_rollup_upsert_failed", metric_date=metric_date)
        raise

    counts = {
        "device_rows": len(device_rows),
        "category_rows": len(category_rows),
        "app_rows": len(app_rows),
    }
    log.info("postgres_rollups_upserted", metric_date=metric_date, **counts)
    return counts


def verify_rollup_quality(
    metric_date: str,
    pg_conn: PostgresConnectionLike,
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, int]:
    """Assert cross-table duration equality and non-negative values for metric_date."""
    log = logger or configure_logging()
    with pg_conn.cursor() as cur:
        cur.execute(POSTGRES_QUALITY_CHECK_SQL, {"metric_date": metric_date})
        row = cur.fetchone()

    if row is None:
        raise RollupQualityError(f"Quality check returned no result for {metric_date}")

    device_total = int(row[0])
    category_total = int(row[1])
    app_total = int(row[2])
    negative_rows = int(row[3])

    metrics = {
        "device_total": device_total,
        "category_total": category_total,
        "app_total": app_total,
        "negative_rows": negative_rows,
    }

    if negative_rows > 0:
        log.error("rollup_quality_negative_values", metric_date=metric_date, **metrics)
        raise RollupQualityError(
            f"Found {negative_rows} negative rollup rows for {metric_date}"
        )

    if category_total != device_total or app_total != device_total:
        log.error("rollup_quality_mismatch", metric_date=metric_date, **metrics)
        raise RollupQualityError(
            f"Duration mismatch for {metric_date}: "
            f"device={device_total}, category={category_total}, app={app_total}"
        )

    log.info("rollup_quality_verified", metric_date=metric_date, **metrics)
    return metrics


def prune_stale_alerts(
    pg_conn: PostgresConnectionLike,
    *,
    retention_days: int = 7,
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, int]:
    """Delete PostgreSQL focus_alerts rows older than retention_days."""
    if retention_days < 1 or retention_days > MAX_ALERT_RETENTION_DAYS:
        raise ValueError(
            f"retention_days must be between 1 and {MAX_ALERT_RETENTION_DAYS} "
            f"(got {retention_days})"
        )
    log = logger or configure_logging()
    try:
        with pg_conn.cursor() as cur:
            cur.execute(POSTGRES_CHECK_ALERTS_TABLE_SQL)
            exists_row = cur.fetchone()
            if not (exists_row and bool(exists_row[0])):
                log.info(
                    "alerts_table_missing_skip_prune",
                    retention_days=retention_days,
                )
                return {"deleted_rows": 0, "retention_days": retention_days}

            cur.execute(
                POSTGRES_PRUNE_STALE_ALERTS_SQL,
                {"retention_days": retention_days},
            )
            deleted_row = cur.fetchone()
            deleted_rows = int(deleted_row[0]) if deleted_row else 0
        pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        log.exception("stale_alerts_prune_failed", retention_days=retention_days)
        raise

    result = {"deleted_rows": deleted_rows, "retention_days": retention_days}
    log.info("stale_alerts_pruned", **result)
    return result


def rollup_alerts_for_dates(
    metric_dates: Sequence[str],
    pg_conn: PostgresConnectionLike,
    *,
    alert_timezone: str = "Asia/Taipei",
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, int]:
    """Roll up raw focus_alerts into daily_alert_summary before retention pruning.

    Only overwrites dates that have live rows in `focus_alerts` so backfills spanning
    beyond the 7-day raw retention window never erase preserved Gold summaries.
    """
    log = logger or configure_logging()
    results: dict[str, int] = {}
    try:
        with pg_conn.cursor() as cur:
            cur.execute(POSTGRES_CHECK_ALERTS_TABLE_SQL)
            exists_row = cur.fetchone()
            if not (exists_row and bool(exists_row[0])):
                log.info("alerts_table_missing_skip_rollup", dates_count=len(metric_dates))
                return {d: 0 for d in metric_dates}

            cur.execute(POSTGRES_ENSURE_DAILY_ALERT_SUMMARY_SQL)

            for metric_date in metric_dates:
                params = {"metric_date": metric_date, "alert_timezone": alert_timezone}
                cur.execute(POSTGRES_COUNT_RAW_ALERTS_FOR_DATE_SQL, params)
                cnt_row = cur.fetchone()
                raw_count = int(cnt_row[0]) if cnt_row else 0
                if raw_count == 0:
                    results[metric_date] = 0
                    continue

                cur.execute(
                    POSTGRES_DELETE_ALERT_SUMMARY_DATE_SQL,
                    {"metric_date": metric_date},
                )
                cur.execute(POSTGRES_ROLLUP_ALERTS_DATE_SQL, params)
                ins_row = cur.fetchone()
                results[metric_date] = int(ins_row[0]) if ins_row else 0
        pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        log.exception("alert_summary_rollup_failed", dates_count=len(metric_dates))
        raise

    log.info(
        "alert_summary_rollup_completed",
        dates_count=len(metric_dates),
        summary_rows_written=sum(results.values()),
        alert_timezone=alert_timezone,
    )
    return results
