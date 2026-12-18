from __future__ import annotations

import gzip
import time
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any, Protocol
from uuid import uuid4

import structlog

from focus_shield.contracts import build_raw_s3_key
from focus_shield_stream.metrics import STREAM_S3_FLUSHES_TOTAL


class S3PutClient(Protocol):
    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str,
        ContentEncoding: str,
    ) -> Any: ...


class S3ColdArchiver:
    """Kappa-Lite micro-batch flusher bridging live stream events into the S3 Cold Path."""

    def __init__(
        self,
        *,
        s3_client: S3PutClient,
        bucket: str,
        max_batch_events: int = 50,
        flush_interval_sec: float = 30.0,
        logger: structlog.stdlib.BoundLogger | None = None,
    ) -> None:
        self._s3 = s3_client
        self._bucket = bucket
        self._max_batch_events = max(1, max_batch_events)
        self._flush_interval_sec = max(1.0, flush_interval_sec)
        self._logger = logger
        self._buffers: dict[tuple[str, date], list[str]] = defaultdict(list)
        self._buffered_count = 0
        self._last_flush = time.monotonic()

    @property
    def buffered_count(self) -> int:
        return self._buffered_count

    def add_line(self, *, source: str, event_date: date, raw_json_line: str) -> None:
        self._buffers[(source, event_date)].append(raw_json_line.strip())
        self._buffered_count += 1

    def should_flush(self, now_monotonic: float | None = None) -> bool:
        if self._buffered_count == 0:
            return False
        if self._buffered_count >= self._max_batch_events:
            return True
        now = time.monotonic() if now_monotonic is None else now_monotonic
        return (now - self._last_flush) >= self._flush_interval_sec

    def flush(self) -> list[str]:
        """Upload all buffered (source, event_date) partitions as gzipped JSONL to S3.

        Preserves any partition that fails to upload so callers never commit Kafka offsets
        for unpersisted batches.
        """
        if self._buffered_count == 0:
            return []

        uploaded_keys: list[str] = []
        stamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
        keys_to_flush = list(self._buffers.keys())

        for source, event_date in keys_to_flush:
            lines = self._buffers[(source, event_date)]
            if not lines:
                continue
            batch_id = f"stream-{stamp}-{uuid4().hex[:8]}"
            s3_key = build_raw_s3_key(source=source, event_date=event_date, batch_id=batch_id)
            payload = gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))

            try:
                self._s3.put_object(
                    Bucket=self._bucket,
                    Key=s3_key,
                    Body=payload,
                    ContentType="application/x-ndjson",
                    ContentEncoding="gzip",
                )
            except Exception:
                STREAM_S3_FLUSHES_TOTAL.labels(status="failed").inc()
                if self._logger is not None:
                    self._logger.exception(
                        "stream_s3_flush_failed",
                        bucket=self._bucket,
                        s3_key=s3_key,
                        record_count=len(lines),
                        source=source,
                        batch_id=batch_id,
                    )
                raise

            STREAM_S3_FLUSHES_TOTAL.labels(status="success").inc()
            uploaded_keys.append(s3_key)
            del self._buffers[(source, event_date)]
            self._buffered_count -= len(lines)
            if self._logger is not None:
                self._logger.info(
                    "stream_s3_flushed",
                    bucket=self._bucket,
                    s3_key=s3_key,
                    record_count=len(lines),
                    payload_bytes=len(payload),
                    source=source,
                    batch_id=batch_id,
                )

        self._last_flush = time.monotonic()
        return uploaded_keys
