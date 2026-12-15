from __future__ import annotations

import gzip
import io
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from focus_shield.contracts import (
    ActivityCategory,
    RawActivityEvent,
    RawPingEvent,
    build_raw_s3_key,
)
from focus_shield_etl.clickhouse_sink import event_to_clickhouse_row
from focus_shield_etl.config import EtlWorkerSettings
from focus_shield_etl.logging import configure_logging
from focus_shield_etl.metrics import ETL_RECORDS_TOTAL, SQS_DLQ_MESSAGES, SQS_QUEUE_MESSAGES
from focus_shield_etl.processor import BatchProcessor
from focus_shield_etl.worker import extract_source_from_sqs_body, refresh_queue_depth_metrics


class _StubS3:
    def __init__(self, objects: dict[tuple[str, str], bytes]) -> None:
        self._objects = objects

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self._objects[(Bucket, Key)])}


class _MemorySink:
    def __init__(self) -> None:
        self.rows: list[tuple[str, RawActivityEvent]] = []

    def insert_events(self, events: Sequence[RawActivityEvent], batch_id: str) -> int:
        for event in events:
            self.rows.append((batch_id, event))
        return len(events)


def _gzip_lines(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        gz.write(("\n".join(lines) + "\n").encode("utf-8"))
    return buf.getvalue()


def _s3_event_body(bucket: str, key: str) -> str:
    return json.dumps(
        {
            "Records": [
                {
                    "eventSource": "aws:s3",
                    "eventName": "ObjectCreated:Put",
                    "s3": {
                        "bucket": {"name": bucket},
                        "object": {"key": key.replace("=", "%3D")},
                    },
                }
            ]
        }
    )


def _make_event(
    event_id: str,
    started_at: datetime,
    duration_sec: int,
) -> RawActivityEvent:
    return RawActivityEvent(
        event_id=UUID(event_id),
        source="ios-screentime-mock",
        device_id="iphone-15-pro",
        device_name="iPhone 15 Pro",
        app_name="Instagram",
        title="Reels feed",
        category=ActivityCategory.SOCIAL,
        started_at=started_at,
        ended_at=started_at + timedelta(seconds=duration_sec),
        duration_sec=duration_sec,
        metadata={"pickups": 2},
    )


def test_processor_ingests_valid_and_splits_midnight_events() -> None:
    bucket = "focus-shield-raw-logs"
    key = build_raw_s3_key("ios-screentime-mock", date(2026, 12, 14), "batch-01")
    normal = _make_event(
        "550e8400-e29b-41d4-a716-446655440001",
        datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC),
        600,
    )
    crosser = _make_event(
        "550e8400-e29b-41d4-a716-446655440002",
        datetime(2026, 12, 14, 23, 50, 0, tzinfo=UTC),
        1200,
    )
    payload = _gzip_lines([normal.model_dump_json(), crosser.model_dump_json()])

    sink = _MemorySink()
    processor = BatchProcessor(
        s3_client=_StubS3({(bucket, key): payload}),
        sink=sink,
        logger=configure_logging(),
        batch_insert_size=2,
    )

    stats = processor.process_sqs_message(_s3_event_body(bucket, key))
    assert stats.batches_processed == 1
    assert stats.ingested_rows == 3
    assert stats.invalid_records == 0
    assert len(sink.rows) == 3

    row_tuple = event_to_clickhouse_row(sink.rows[0][1], "batch-01")
    assert row_tuple[0] == date(2026, 12, 14)
    assert row_tuple[2] == "batch-01"
    assert row_tuple[8] == "Social"
    assert row_tuple[12] == '{"pickups":2}'


def test_processor_isolates_invalid_records_and_ingests_valid_ones() -> None:
    bucket = "focus-shield-raw-logs"
    key = build_raw_s3_key("ios-screentime-mock", date(2026, 12, 14), "batch-partial")
    valid = _make_event(
        "550e8400-e29b-41d4-a716-446655440010",
        datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC),
        300,
    )
    payload = _gzip_lines([valid.model_dump_json(), "{corrupt-json", '{"duration_sec": -1}'])

    before_invalid = ETL_RECORDS_TOTAL.labels(
        source="ios-screentime-mock", status="invalid"
    )._value.get()

    sink = _MemorySink()
    processor = BatchProcessor(
        s3_client=_StubS3({(bucket, key): payload}),
        sink=sink,
        logger=configure_logging(),
    )

    stats = processor.process_sqs_message(_s3_event_body(bucket, key))
    after_invalid = ETL_RECORDS_TOTAL.labels(
        source="ios-screentime-mock", status="invalid"
    )._value.get()

    assert stats.ingested_rows == 1
    assert stats.invalid_records == 2
    assert after_invalid - before_invalid == 2


def test_processor_ignores_s3_test_event() -> None:
    sink = _MemorySink()
    processor = BatchProcessor(
        s3_client=_StubS3({}),
        sink=sink,
        logger=configure_logging(),
    )
    stats = processor.process_sqs_message(
        json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"})
    )
    assert stats.batches_processed == 0
    assert stats.ingested_rows == 0


def test_processor_raises_on_corrupt_gzip_so_sqs_retries_to_dlq() -> None:
    bucket = "focus-shield-raw-logs"
    key = build_raw_s3_key("ios-screentime-mock", date(2026, 12, 14), "batch-corrupt")
    sink = _MemorySink()
    processor = BatchProcessor(
        s3_client=_StubS3({(bucket, key): b"not-a-gzip-stream"}),
        sink=sink,
        logger=configure_logging(),
    )

    with pytest.raises(OSError):
        processor.process_sqs_message(_s3_event_body(bucket, key))
    assert sink.rows == []


def test_processor_normalizes_raw_ping_events_and_splits_midnight() -> None:
    bucket = "focus-shield-raw-logs"
    key = build_raw_s3_key("chat-ping-mock", date(2026, 12, 15), "batch-ping-01")
    ping = RawPingEvent(
        event_id=UUID("550e8400-e29b-41d4-a716-446655440555"),
        source="chat-ping-mock",
        device_id="macbook-pro-14",
        device_name="MacBook Pro 14",
        app_name="Slack",
        title="#alerts-ops thread",
        category=ActivityCategory.COMMUNICATION,
        observed_at=datetime(2026, 12, 15, 23, 58, 0, tzinfo=UTC),
        heartbeat_sec=240,
        metadata={"mentions": 2},
    )
    payload = _gzip_lines([ping.model_dump_json()])
    sink = _MemorySink()
    processor = BatchProcessor(
        s3_client=_StubS3({(bucket, key): payload}),
        sink=sink,
        logger=configure_logging(),
    )

    stats = processor.process_sqs_message(_s3_event_body(bucket, key))
    assert stats.ingested_rows == 2
    assert stats.invalid_records == 0
    assert sink.rows[0][1].duration_sec == 120
    assert sink.rows[1][1].duration_sec == 120
    assert sink.rows[0][1].metadata["normalized_from"] == "ping"


def test_extract_source_from_sqs_body_and_queue_depth_metrics() -> None:
    key = build_raw_s3_key("browser-ext-mock", date(2026, 12, 15), "batch-x")
    assert extract_source_from_sqs_body(_s3_event_body("focus-shield-raw-logs", key)) == (
        "browser-ext-mock"
    )
    assert extract_source_from_sqs_body("{not-json") == "unknown"

    class _StubSqs:
        def get_queue_attributes(
            self,
            *,
            QueueUrl: str,
            AttributeNames: list[str],
        ) -> dict[str, dict[str, str]]:
            if "dlq" in QueueUrl:
                return {"Attributes": {"ApproximateNumberOfMessages": "2"}}
            return {"Attributes": {"ApproximateNumberOfMessages": "5"}}

    main_depth, dlq_depth = refresh_queue_depth_metrics(
        sqs_client=_StubSqs(),
        queue_name="focus-shield-ingest-queue",
        queue_url="http://localhost:4566/000/focus-shield-ingest-queue",
        dlq_name="focus-shield-ingest-dlq",
        dlq_url="http://localhost:4566/000/focus-shield-ingest-dlq",
        logger=configure_logging(),
    )
    assert (main_depth, dlq_depth) == (5, 2)
    assert SQS_QUEUE_MESSAGES.labels(queue_name="focus-shield-ingest-queue")._value.get() == 5.0
    assert SQS_DLQ_MESSAGES.labels(queue_name="focus-shield-ingest-dlq")._value.get() == 2.0


def test_etl_settings_boto3_kwargs_localstack_vs_aws_iam() -> None:
    local_cfg = EtlWorkerSettings(aws_endpoint_url="http://localstack:4566")
    assert local_cfg.boto3_client_kwargs() == {
        "region_name": "us-east-1",
        "endpoint_url": "http://localstack:4566",
        "aws_access_key_id": "test",
        "aws_secret_access_key": "test",
    }

    aws_iam_cfg = EtlWorkerSettings(
        aws_endpoint_url="",
        aws_access_key_id="",
        aws_secret_access_key="",
    )
    assert aws_iam_cfg.aws_endpoint_url is None
    assert aws_iam_cfg.boto3_client_kwargs() == {"region_name": "us-east-1"}

