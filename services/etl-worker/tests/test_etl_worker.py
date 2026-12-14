from __future__ import annotations

import gzip
import io
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from focus_shield.contracts import ActivityCategory, RawActivityEvent, build_raw_s3_key
from focus_shield_etl.clickhouse_sink import event_to_clickhouse_row
from focus_shield_etl.logging import configure_logging
from focus_shield_etl.metrics import ETL_RECORDS_TOTAL
from focus_shield_etl.processor import BatchProcessor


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
