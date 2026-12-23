from __future__ import annotations

from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


class StreamWorkerSettings(BaseSettings):
    """Runtime settings for the FocusShield Kafka/Redpanda stream worker."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "focus-shield-stream-worker"
    stream_metrics_port: int = 9102

    # Redpanda / Kafka broker & topics
    kafka_bootstrap_servers: str = "localhost:19092"
    kafka_events_topic: str = "focus_shield.events"
    kafka_events_dlq_topic: str = "focus_shield.events.dlq"
    kafka_alerts_topic: str = "focus_shield.alerts"
    kafka_events_partitions: int = 3
    alert_consumer_group: str = "focus-shield-alert-engine"
    archiver_consumer_group: str = "focus-shield-s3-archiver"

    # Sliding-window alert rule thresholds
    doomscrolling_window_sec: int = 1800  # 30 minutes
    doomscrolling_threshold_sec: int = 1200  # 20 minutes
    doomscrolling_critical_sec: int = 2400  # 40 minutes
    ping_burst_window_sec: int = 300  # 5 minutes
    ping_burst_threshold: int = 10
    ping_burst_critical: int = 20
    late_night_start_hour_utc: int = 23
    late_night_end_hour_utc: int = 6
    alert_timezone: str = "Asia/Taipei"
    alert_cooldown_sec: int = 900  # 15 minutes

    # Kappa-Lite S3 Cold Path micro-batch archiver
    enable_s3_archiver: bool = True
    s3_flush_max_events: int = 50
    s3_flush_interval_sec: float = 30.0
    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    s3_bucket: str = "focus-shield-raw-logs"

    # PostgreSQL serving store (focus_alerts table)
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "focus_shield"
    postgres_password: str = "focus_shield"
    postgres_db: str = "focus_shield"

    def boto3_client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"region_name": self.aws_region}
        if self.aws_endpoint_url:
            kwargs["endpoint_url"] = self.aws_endpoint_url
        if self.aws_access_key_id and self.aws_secret_access_key:
            kwargs["aws_access_key_id"] = self.aws_access_key_id
            kwargs["aws_secret_access_key"] = self.aws_secret_access_key
        return kwargs
