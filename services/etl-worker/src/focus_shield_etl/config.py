from __future__ import annotations

from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class EtlWorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = "http://localhost:4566"
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None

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

    @field_validator(
        "aws_endpoint_url",
        "aws_access_key_id",
        "aws_secret_access_key",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    def boto3_client_kwargs(self) -> dict[str, Any]:
        """Build boto3 kwargs supporting both LocalStack and AWS IAM (IMDSv2)."""
        kwargs: dict[str, Any] = {"region_name": self.aws_region}
        if self.aws_endpoint_url:
            kwargs["endpoint_url"] = self.aws_endpoint_url
            kwargs["aws_access_key_id"] = self.aws_access_key_id or "test"
            kwargs["aws_secret_access_key"] = self.aws_secret_access_key or "test"
        elif self.aws_access_key_id and self.aws_secret_access_key:
            kwargs["aws_access_key_id"] = self.aws_access_key_id
            kwargs["aws_secret_access_key"] = self.aws_secret_access_key
        return kwargs
