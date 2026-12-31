from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class RollupSettings(BaseSettings):
    """Runtime settings for the daily_screentime_rollup OLAP pipeline."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "focus-shield-airflow"

    clickhouse_host: str = "clickhouse"
    clickhouse_port: int = 8123
    clickhouse_user: str = "focus_shield"
    clickhouse_password: str = "focus_shield"
    clickhouse_database: str = "focus_shield"

    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_user: str = "focus_shield"
    postgres_password: str = "focus_shield"
    postgres_db: str = "focus_shield"

    alert_retention_days: int = 7
    alert_timezone: str = "Asia/Taipei"
    rollup_timezone: str = "Asia/Taipei"
