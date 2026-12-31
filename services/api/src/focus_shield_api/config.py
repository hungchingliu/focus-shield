from __future__ import annotations

from enum import StrEnum
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class ApiMode(StrEnum):
    """Modular deployment mode enabling single-pod or split query/ingest planes."""

    ALL = "all"
    QUERY = "query"
    INGEST = "ingest"


class ApiSettings(BaseSettings):
    """Runtime settings for the FocusShield FastAPI serving & ingest API."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "focus-shield-api"
    api_mode: ApiMode = ApiMode.ALL
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"
    )

    # Redpanda / Kafka Hot Path settings (empty bootstrap disables Kafka client in unit tests)
    kafka_bootstrap_servers: str = ""
    kafka_events_topic: str = "focus_shield.events"
    kafka_alerts_topic: str = "focus_shield.alerts"
    ingest_api_key: str = "focus-shield-ingest-dev-key"
    sse_heartbeat_sec: float = 15.0

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "focus_shield"
    postgres_password: str = "focus_shield"
    postgres_db: str = "focus_shield"

    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "focus_shield"
    clickhouse_password: str = "focus_shield"
    clickhouse_database: str = "focus_shield"
    display_timezone: str = "Asia/Taipei"

    @property
    def postgres_async_dsn(self) -> str:
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+asyncpg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]
