from __future__ import annotations

import gzip
import io
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import structlog
from pydantic import ValidationError

from focus_shield.contracts import (
    RawActivityEvent,
    S3ObjectRef,
    parse_raw_record_json,
    parse_s3_event_notification,
    split_event_at_utc_midnight,
)
from focus_shield_etl.clickhouse_sink import EventSink
from focus_shield_etl.metrics import (
    ETL_BATCH_DURATION_SECONDS,
    ETL_BATCHES_TOTAL,
    ETL_RECORDS_TOTAL,
)


class S3DownloadClient(Protocol):
    def get_object(self, *, Bucket: str, Key: str) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class BatchStats:
    batches_processed: int = 0
    ingested_rows: int = 0
    invalid_records: int = 0


class BatchProcessor:
    """Parses S3 -> SQS events, validates JSONL.gz batches, and writes to ClickHouse."""

    def __init__(
        self,
        *,
        s3_client: S3DownloadClient,
        sink: EventSink,
        logger: structlog.stdlib.BoundLogger,
        batch_insert_size: int = 500,
    ) -> None:
        self._s3_client = s3_client
        self._sink = sink
        self._logger = logger
        self._batch_insert_size = batch_insert_size

    def process_sqs_message(self, raw_body: str) -> BatchStats:
        refs = parse_s3_event_notification(raw_body)
        if not refs:
            self._logger.info("s3_test_event_ignored")
            return BatchStats()

        total_ingested = 0
        total_invalid = 0
        for ref in refs:
            ingested, invalid = self._process_s3_object(ref)
            total_ingested += ingested
            total_invalid += invalid

        return BatchStats(
            batches_processed=len(refs),
            ingested_rows=total_ingested,
            invalid_records=total_invalid,
        )

    def _process_s3_object(self, ref: S3ObjectRef) -> tuple[int, int]:
        log = self._logger.bind(batch_id=ref.batch_id, source=ref.source)
        started = time.perf_counter()
        ingested_rows = 0
        invalid_records = 0

        try:
            response = self._s3_client.get_object(Bucket=ref.bucket, Key=ref.key)
            raw_bytes: bytes = response["Body"].read()

            buffer: list[RawActivityEvent] = []
            with gzip.GzipFile(fileobj=io.BytesIO(raw_bytes), mode="rb") as gz:
                for line_number, raw_line in enumerate(gz, start=1):
                    line = raw_line.decode("utf-8").strip()
                    if not line:
                        continue
                    try:
                        event = parse_raw_record_json(line)
                    except ValidationError as exc:
                        invalid_records += 1
                        ETL_RECORDS_TOTAL.labels(source=ref.source, status="invalid").inc()
                        log.warning(
                            "record_validation_failed",
                            s3_key=ref.key,
                            line_number=line_number,
                            error=str(exc),
                        )
                        continue

                    segments = split_event_at_utc_midnight(event)
                    buffer.extend(segments)
                    if len(buffer) >= self._batch_insert_size:
                        ingested_rows += self._sink.insert_events(buffer, batch_id=ref.batch_id)
                        buffer.clear()

            if buffer:
                ingested_rows += self._sink.insert_events(buffer, batch_id=ref.batch_id)
                buffer.clear()

        except Exception as exc:
            ETL_BATCHES_TOTAL.labels(source=ref.source, status="failed").inc()
            log.error(
                "batch_processing_failed",
                bucket=ref.bucket,
                s3_key=ref.key,
                error=str(exc),
            )
            raise

        duration_sec = time.perf_counter() - started
        if ingested_rows > 0:
            ETL_RECORDS_TOTAL.labels(source=ref.source, status="ingested").inc(ingested_rows)
        ETL_BATCHES_TOTAL.labels(source=ref.source, status="success").inc()
        ETL_BATCH_DURATION_SECONDS.labels(source=ref.source).observe(duration_sec)
        log.info(
            "batch_ingested",
            bucket=ref.bucket,
            s3_key=ref.key,
            record_count=ingested_rows,
            invalid_count=invalid_records,
            duration_ms=round(duration_sec * 1000, 2),
        )
        return ingested_rows, invalid_records
