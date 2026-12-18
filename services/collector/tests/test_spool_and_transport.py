from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from focus_shield.contracts import ActivityCategory, RawActivityEvent
from focus_shield_collector.aggregator import build_deterministic_event_id
from focus_shield_collector.spool import SQLiteSpool
from focus_shield_collector.transport import (
    HttpIngestTransport,
    HybridTransport,
    S3ColdTransport,
    TransportError,
)


def _make_event(
    app_name: str = "YouTube",
    source: str = "browser-ext",
    offset_min: int = 0,
) -> RawActivityEvent:
    start = datetime(2026, 12, 18, 12, offset_min, 0, tzinfo=UTC)
    end = start + timedelta(seconds=60)
    return RawActivityEvent(
        event_id=build_deterministic_event_id(
            device_id="macos-test",
            source=source,
            app_name=app_name,
            started_at=start,
            ended_at=end,
        ),
        source=source,
        device_id="macos-test",
        device_name="Test Mac",
        app_name=app_name,
        title="",
        category=ActivityCategory.ENTERTAINMENT,
        started_at=start,
        ended_at=end,
        duration_sec=60,
        metadata={},
    )


class _FakeS3Client:
    def __init__(self) -> None:
        self.uploads: list[dict[str, Any]] = []

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str,
        ContentEncoding: str,
    ) -> dict[str, Any]:
        self.uploads.append(
            {
                "bucket": Bucket,
                "key": Key,
                "body": Body,
                "content_type": ContentType,
                "content_encoding": ContentEncoding,
            }
        )
        return {"ETag": "fake"}


def test_sqlite_spool_enqueue_dedupe_backoff_and_ack(tmp_path: Path) -> None:
    spool = SQLiteSpool(tmp_path / "spool.db")
    try:
        ev1 = _make_event(offset_min=0)
        ev2 = _make_event(offset_min=1)
        assert spool.enqueue([ev1, ev2]) == 2
        # Duplicate enqueue is idempotently ignored via UNIQUE(event_id).
        assert spool.enqueue([ev1]) == 0

        pending = spool.fetch_pending(limit=10, now_epoch=1000.0)
        assert len(pending) == 2

        spool.mark_failed(
            [pending[0].row_id],
            error="offline",
            base_backoff_sec=30.0,
            now_epoch=1000.0,
        )
        # First event is deferred until 1030.0; second remains immediately fetchable.
        eligible = spool.fetch_pending(limit=10, now_epoch=1010.0)
        assert [e.row_id for e in eligible] == [pending[1].row_id]

        # After backoff expires, both are returned.
        eligible_after = spool.fetch_pending(limit=10, now_epoch=1040.0)
        assert len(eligible_after) == 2

        spool.mark_acked([e.row_id for e in eligible_after])
        stats = spool.stats()
        assert stats.pending_count == 0
        assert stats.acked_count == 2
    finally:
        spool.close()


def test_http_s3_and_hybrid_transports(tmp_path: Path) -> None:
    spool = SQLiteSpool(tmp_path / "spool.db")
    try:
        spool.enqueue(
            [
                _make_event(source="browser-ext", offset_min=0),
                _make_event(source="macos-window", offset_min=1),
            ]
        )
        pending = spool.fetch_pending(limit=10)

        # 1. HTTP 202 success
        def _ok_handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["X-API-Key"] == "secret-key"
            body = json.loads(request.content)
            assert len(body["events"]) == 2
            return httpx.Response(202, json={"accepted": 2, "topic": "focus_shield.events"})

        ok_client = httpx.Client(transport=httpx.MockTransport(_ok_handler))
        http_ok = HttpIngestTransport(
            ingest_url="http://localhost:8000/v1/ingest/events",
            api_key="secret-key",
            client=ok_client,
        )
        res = http_ok.deliver(pending)
        assert res.transport == "http"
        assert res.delivered_count == 2

        # 2. S3ColdTransport groups by (source, event_date) and compresses JSONL.
        fake_s3 = _FakeS3Client()
        s3_transport = S3ColdTransport(bucket="focus-shield-raw-logs", s3_client=fake_s3)
        s3_res = s3_transport.deliver(pending)
        assert s3_res.transport == "s3"
        assert len(fake_s3.uploads) == 2
        keys = sorted(u["key"] for u in fake_s3.uploads)
        assert keys[0].startswith("raw/browser-ext/dt=2026-12-18/collector-")
        assert keys[1].startswith("raw/macos-window/dt=2026-12-18/collector-")
        decompressed = gzip.decompress(fake_s3.uploads[0]["body"]).decode("utf-8").strip()
        assert json.loads(decompressed)["device_id"] == "macos-test"

        # 3. HybridTransport holds young events when HTTP fails, falls back to S3 when aged.
        def _fail_handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        http_fail = HttpIngestTransport(
            ingest_url="http://localhost:8000/v1/ingest/events",
            api_key="secret-key",
            client=httpx.Client(transport=httpx.MockTransport(_fail_handler)),
        )
        hybrid = HybridTransport(
            http_transport=http_fail,
            s3_transport=s3_transport,
            s3_fallback_age_sec=300,
        )
        with pytest.raises(TransportError):
            hybrid.deliver(pending, now_epoch=pending[0].created_at_epoch + 30.0)

        fallback_res = hybrid.deliver(pending, now_epoch=pending[0].created_at_epoch + 600.0)
        assert fallback_res.transport == "s3"
        assert fallback_res.delivered_count == 2
    finally:
        spool.close()
