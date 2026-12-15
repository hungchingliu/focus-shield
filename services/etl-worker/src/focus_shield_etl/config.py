from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class EtlWorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = "http://localhost:4566"
    aws_access_key_id: str = "test"
    aws_secret_access_key: str = "test"

    s3_bucket: str = "focus-shield-raw-logs"
    sqs_queue_name: str = "focus-shield-ingest-queue"
    sqs_dlq_name: str = "focus-shield-ingest-dlq"
    sqs_max_receive_count: int = 3

    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "focus_shield"
    clickhouse_password: str = "focus_shield"
    clickhouse_database: str = "focus_shield"

    etl_metrics_port: int = 9101
    etl_poll_wait_seconds: int = 5
    etl_batch_insert_size: int = 500
    etl_queue_metrics_interval_seconds: int = 5
