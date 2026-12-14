from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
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
    POSTGRES_QUALITY_CHECK_SQL,
    POSTGRES_UPSERT_APP_SQL,
    POSTGRES_UPSERT_CATEGORY_SQL,
    POSTGRES_UPSERT_DEVICE_SQL,
)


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


def extract_clickhouse_rollups(
    metric_date: str,
    ch_client: ClickHouseQueryClient,
    logger: structlog.stdlib.BoundLogger | None = None,
) -> dict[str, Any]:
    """Extract deduplicated (FINAL) device, category, and app rollups for metric_date."""
    log = logger or configure_logging()
    params = {"metric_date": metric_date}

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
    """Idempotently upsert all three summary tables in a single PostgreSQL transaction."""
    log = logger or configure_logging()
    metric_date = str(payload["metric_date"])
    device_rows: list[dict[str, Any]] = list(payload.get("device_rows", []))
    category_rows: list[dict[str, Any]] = list(payload.get("category_rows", []))
    app_rows: list[dict[str, Any]] = list(payload.get("app_rows", []))

    try:
        with pg_conn.cursor() as cur:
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
