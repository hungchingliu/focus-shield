from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

ETL_BATCHES_TOTAL = Counter(
    "focus_shield_etl_batches_total",
    "Total raw log batches processed by the ETL worker",
    labelnames=("source", "status"),
)

ETL_RECORDS_TOTAL = Counter(
    "focus_shield_etl_records_total",
    "Total activity event records processed by the ETL worker",
    labelnames=("source", "status"),
)

ETL_DLQ_TOTAL = Counter(
    "focus_shield_etl_dlq_total",
    "Total messages expected to route to SQS DLQ after exhausting retries",
    labelnames=("source", "reason"),
)

ETL_BATCH_DURATION_SECONDS = Histogram(
    "focus_shield_etl_batch_duration_seconds",
    "End-to-end processing latency per S3 batch file in seconds",
    labelnames=("source",),
)

SQS_QUEUE_MESSAGES = Gauge(
    "focus_shield_sqs_queue_messages",
    "Approximate visible messages in the SQS ingest queue",
    labelnames=("queue_name",),
)

SQS_DLQ_MESSAGES = Gauge(
    "focus_shield_sqs_dlq_messages",
    "Approximate visible messages in the SQS dead-letter queue",
    labelnames=("queue_name",),
)
