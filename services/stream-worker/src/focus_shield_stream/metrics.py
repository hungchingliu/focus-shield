from __future__ import annotations

from prometheus_client import Counter, Gauge

STREAM_EVENTS_CONSUMED_TOTAL = Counter(
    "focus_shield_stream_events_consumed_total",
    "Total raw stream records consumed from Redpanda/Kafka by consumer group, source, and status",
    labelnames=("group", "source", "status"),
)

STREAM_ALERTS_FIRED_TOTAL = Counter(
    "focus_shield_stream_alerts_fired_total",
    "Total real-time behavioral alerts emitted by the FocusShield stream alert engine",
    labelnames=("rule_id", "severity"),
)

STREAM_DLQ_TOTAL = Counter(
    "focus_shield_stream_dlq_total",
    "Total malformed or unprocessable stream records routed to focus_shield.events.dlq",
    labelnames=("group", "reason"),
)

STREAM_CONSUMER_LAG = Gauge(
    "focus_shield_stream_consumer_lag",
    "Current Kafka consumer lag (end_offset - committed_offset) per consumer group and partition",
    labelnames=("group", "topic", "partition"),
)

STREAM_S3_FLUSHES_TOTAL = Counter(
    "focus_shield_stream_s3_flushes_total",
    "Total Kappa-Lite micro-batch .jsonl.gz flushes uploaded to S3 cold storage",
    labelnames=("status",),
)
