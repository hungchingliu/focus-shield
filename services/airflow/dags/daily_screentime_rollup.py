from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from airflow.decorators import dag, task
from airflow.operators.python import get_current_context

from focus_shield_airflow.config import RollupSettings
from focus_shield_airflow.logging import configure_logging
from focus_shield_airflow.rollup import (
    build_clickhouse_client,
    build_postgres_connection,
    extract_clickhouse_rollups,
    upsert_postgres_summaries,
    verify_rollup_quality,
)


def _resolve_metric_date() -> str:
    context = get_current_context()
    dag_run = context.get("dag_run")
    if dag_run is not None and isinstance(dag_run.conf, dict):
        override = dag_run.conf.get("metric_date")
        if isinstance(override, str) and override.strip():
            return override.strip()
    return str(context["ds"])


@dag(
    dag_id="daily_screentime_rollup",
    description=(
        "Daily OLAP rollup from ClickHouse raw_activity_events (FINAL) "
        "to PostgreSQL serving summary tables."
    ),
    schedule="15 0 * * *",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "focus-shield",
        "retries": 2,
        "retry_delay": timedelta(minutes=1),
    },
    tags=["focus-shield", "olap", "screentime"],
)
def daily_screentime_rollup() -> None:
    @task(task_id="extract_clickhouse_rollups")
    def extract_task() -> dict[str, Any]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        metric_date = _resolve_metric_date()
        ch_client = build_clickhouse_client(settings)
        try:
            return extract_clickhouse_rollups(metric_date, ch_client, logger=logger)
        finally:
            ch_client.close()

    @task(task_id="upsert_postgres_summaries")
    def upsert_task(payload: dict[str, Any]) -> str:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        pg_conn = build_postgres_connection(settings)
        try:
            upsert_postgres_summaries(payload, pg_conn, logger=logger)
            return str(payload["metric_date"])
        finally:
            pg_conn.close()

    @task(task_id="verify_rollup_quality")
    def verify_task(metric_date: str) -> dict[str, int]:
        settings = RollupSettings()
        logger = configure_logging(settings.service_name)
        pg_conn = build_postgres_connection(settings)
        try:
            return verify_rollup_quality(metric_date, pg_conn, logger=logger)
        finally:
            pg_conn.close()

    extracted = extract_task()
    rolled_date = upsert_task(extracted)
    verify_task(rolled_date)


daily_screentime_rollup()
