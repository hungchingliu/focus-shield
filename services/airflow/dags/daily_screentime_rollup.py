from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pendulum
from airflow.decorators import dag, task
from airflow.models.param import Param
from airflow.operators.python import get_current_context

from focus_shield_airflow.config import RollupSettings
from focus_shield_airflow.logging import configure_logging
from focus_shield_airflow.rollup import (
    build_clickhouse_client,
    build_postgres_connection,
    prune_stale_alerts,
    resolve_target_dates,
    rollup_alerts_for_dates,
    rollup_dates_to_postgres,
    verify_rollup_quality_for_dates,
)


def _merge_run_conf() -> tuple[dict[str, Any], str]:
    context = get_current_context()
    merged: dict[str, Any] = {}
    params = context.get("params")
    if isinstance(params, Mapping):
        merged.update(params)
    dag_run = context.get("dag_run")
    if dag_run is not None and isinstance(dag_run.conf, Mapping):
        merged.update(dag_run.conf)
    return merged, str(context["ds"])


@dag(
    dag_id="daily_screentime_rollup",
    description=(
        "Hourly & backfill OLAP rollup from ClickHouse raw_activity_events (FINAL) "
        "to PostgreSQL serving summary tables aligned to Asia/Taipei calendar days."
    ),
    schedule="15 * * * *",
    start_date=pendulum.datetime(2026, 1, 1, tz="Asia/Taipei"),
    catchup=False,
    max_active_runs=1,
    params={
        "metric_date": Param(
            default="",
            type=["null", "string"],
            description="Single local metric date (YYYY-MM-DD). Overrides auto_discover when set.",
        ),
        "days": Param(
            default=None,
            type=["null", "integer"],
            minimum=1,
            maximum=365,
            description="Optional N-day inclusive window ending on end_date/ds (e.g. 30).",
        ),
        "start_date": Param(
            default="",
            type=["null", "string"],
            description="Optional inclusive start date (YYYY-MM-DD) for explicit backfill.",
        ),
        "end_date": Param(
            default="",
            type=["null", "string"],
            description="Optional inclusive end date (YYYY-MM-DD) for range/days window.",
        ),
        "auto_discover": Param(
            default=True,
            type="boolean",
            description="Discover all local dates ingested within lookback_hours (hourly refresh).",
        ),
        "lookback_hours": Param(
            default=48,
            type="integer",
            minimum=1,
            maximum=8760,
            description="ClickHouse ingested_at lookback window (hours) when auto_discover=true.",
        ),
        "alert_retention_days": Param(
            default=None,
            type=["null", "integer"],
            minimum=1,
            maximum=3650,
            description="Optional override for focus_alerts retention window in days (default: 7).",
        ),
    },
    default_args={
        "owner": "focus-shield",
        "retries": 2,
        "retry_delay": timedelta(minutes=1),
    },
    tags=["focus-shield", "olap", "screentime"],
)
def daily_screentime_rollup() -> None:
    @task(task_id="resolve_target_dates")
    def resolve_dates_task() -> list[str]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        conf, default_ds = _merge_run_conf()
        needs_ch = (
            bool(conf.get("auto_discover"))
            and not conf.get("start_date")
            and conf.get("days") in (None, "")
            and not conf.get("metric_date")
        )
        ch_client = build_clickhouse_client(settings) if needs_ch else None
        try:
            return resolve_target_dates(
                conf,
                default_ds,
                ch_client=ch_client,
                rollup_timezone=settings.rollup_timezone,
                logger=logger,
            )
        finally:
            if ch_client is not None:
                ch_client.close()

    @task(task_id="rollup_dates_to_postgres")
    def rollup_task(target_dates: list[str]) -> list[str]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        ch_client = build_clickhouse_client(settings)
        pg_conn = build_postgres_connection(settings)
        try:
            rollup_dates_to_postgres(
                target_dates,
                ch_client,
                pg_conn,
                rollup_timezone=settings.rollup_timezone,
                logger=logger,
            )
            return target_dates
        finally:
            ch_client.close()
            pg_conn.close()

    @task(task_id="verify_rollup_quality")
    def verify_task(rolled_dates: list[str]) -> dict[str, dict[str, int]]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        pg_conn = build_postgres_connection(settings)
        try:
            return verify_rollup_quality_for_dates(rolled_dates, pg_conn, logger=logger)
        finally:
            pg_conn.close()

    @task(task_id="rollup_alerts_to_postgres")
    def rollup_alerts_task(
        rolled_dates: list[str],
        _verified: dict[str, dict[str, int]],
    ) -> dict[str, int]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        pg_conn = build_postgres_connection(settings)
        try:
            return rollup_alerts_for_dates(
                rolled_dates,
                pg_conn,
                alert_timezone=settings.alert_timezone,
                logger=logger,
            )
        finally:
            pg_conn.close()

    @task(task_id="prune_stale_alerts")
    def prune_alerts_task(_alert_rollup: dict[str, int]) -> dict[str, int]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        conf, _ = _merge_run_conf()
        raw_retention = conf.get("alert_retention_days")
        retention_days = (
            int(raw_retention)
            if raw_retention not in (None, "")
            else settings.alert_retention_days
        )
        pg_conn = build_postgres_connection(settings)
        try:
            return prune_stale_alerts(pg_conn, retention_days=retention_days, logger=logger)
        finally:
            pg_conn.close()

    dates = resolve_dates_task()
    rolled = rollup_task(dates)
    verified = verify_task(rolled)
    alert_rollup = rollup_alerts_task(rolled, verified)
    prune_alerts_task(alert_rollup)


daily_screentime_rollup()
