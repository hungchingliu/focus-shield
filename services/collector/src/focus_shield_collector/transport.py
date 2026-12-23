from __future__ import annotations

import gzip
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol
from uuid import uuid4

import boto3
import httpx
import structlog

from focus_shield.contracts import build_raw_s3_key
from focus_shield_collector.config import CollectorConfig, TransportMode
from focus_shield_collector.spool import SpooledEvent


class TransportError(RuntimeError):
    """Raised when an upstream transport fails to deliver a batch."""


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of one transport delivery attempt."""

    transport: str
    delivered_count: int
    details: dict[str, Any]


class EventTransport(Protocol):
    """Pluggable upstream delivery interface (Hot HTTP, Cold S3, or Hybrid)."""

    def deliver(self, events: list[SpooledEvent]) -> DeliveryResult: ...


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


class HttpIngestTransport:
    """Live Hot Path transport posting validated event batches to POST /v1/ingest/events."""

    def __init__(
        self,
        *,
        ingest_url: str,
        api_key: str,
        timeout_sec: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._ingest_url = ingest_url
        self._api_key = api_key
        self._timeout_sec = timeout_sec
        self._external_client = client

    def deliver(self, events: list[SpooledEvent]) -> DeliveryResult:
        if not events:
            return DeliveryResult(transport="http", delivered_count=0, details={})
        payload = {"events": [json.loads(ev.payload_json) for ev in events]}
        headers = {
            "X-API-Key": self._api_key,
            "Content-Type": "application/json",
        }
        try:
            if self._external_client is not None:
                resp = self._external_client.post(
                    self._ingest_url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout_sec,
                )
            else:
                with httpx.Client(timeout=self._timeout_sec) as client:
                    resp = client.post(self._ingest_url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise TransportError(f"HTTP ingest request failed: {exc}") from exc

        if resp.status_code not in {200, 202}:
            raise TransportError(
                f"HTTP ingest rejected batch with status {resp.status_code}: {resp.text[:300]}"
            )

        body = resp.json() if resp.content else {}
        return DeliveryResult(
            transport="http",
            delivered_count=len(events),
            details={"status_code": resp.status_code, "response": body},
        )


class S3ColdTransport:
    """Always-on Cold Path transport writing gzipped JSONL batches directly to S3."""

    def __init__(
        self,
        *,
        bucket: str,
        s3_client: S3PutClient,
    ) -> None:
        if not bucket:
            raise ValueError("s3_bucket must be configured for S3ColdTransport")
        self._bucket = bucket
        self._s3 = s3_client

    def deliver(self, events: list[SpooledEvent]) -> DeliveryResult:
        if not events:
            return DeliveryResult(transport="s3", delivered_count=0, details={"keys": []})

        grouped: dict[tuple[str, date], list[str]] = defaultdict(list)
        for ev in events:
            grouped[(ev.source, date.fromisoformat(ev.event_date))].append(ev.payload_json.strip())

        stamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
        uploaded_keys: list[str] = []

        for (source, event_date), lines in grouped.items():
            batch_id = f"collector-{stamp}-{uuid4().hex[:8]}"
            s3_key = build_raw_s3_key(source=source, event_date=event_date, batch_id=batch_id)
            body = gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))
            try:
                self._s3.put_object(
                    Bucket=self._bucket,
                    Key=s3_key,
                    Body=body,
                    ContentType="application/x-ndjson",
                    ContentEncoding="gzip",
                )
            except Exception as exc:
                raise TransportError(f"S3 PutObject failed for {s3_key}: {exc}") from exc
            uploaded_keys.append(s3_key)

        return DeliveryResult(
            transport="s3",
            delivered_count=len(events),
            details={"bucket": self._bucket, "keys": uploaded_keys},
        )


class HybridTransport:
    """Enterprise default: live HTTP Hot Path first, S3 Cold Path fallback when offline."""

    def __init__(
        self,
        *,
        http_transport: EventTransport,
        s3_transport: EventTransport | None = None,
        s3_fallback_age_sec: int = 300,
        logger: structlog.stdlib.BoundLogger | None = None,
    ) -> None:
        self._http = http_transport
        self._s3 = s3_transport
        self._s3_fallback_age_sec = max(0, s3_fallback_age_sec)
        self._logger = logger

    def deliver(
        self,
        events: list[SpooledEvent],
        *,
        now_epoch: float | None = None,
        force_s3_fallback: bool = False,
    ) -> DeliveryResult:
        if not events:
            return DeliveryResult(transport="hybrid", delivered_count=0, details={})

        try:
            return self._http.deliver(events)
        except TransportError as http_exc:
            if self._s3 is None:
                raise

            now = time.time() if now_epoch is None else now_epoch
            oldest_age = max(0.0, now - min(ev.created_at_epoch for ev in events))
            if not force_s3_fallback and oldest_age < self._s3_fallback_age_sec:
                if self._logger is not None:
                    self._logger.info(
                        "hybrid_http_unavailable_holding_spool",
                        oldest_age_sec=round(oldest_age, 1),
                        s3_fallback_age_sec=self._s3_fallback_age_sec,
                        error=str(http_exc),
                    )
                raise

            if self._logger is not None:
                self._logger.warning(
                    "hybrid_falling_back_to_s3",
                    record_count=len(events),
                    oldest_age_sec=round(oldest_age, 1),
                    http_error=str(http_exc),
                )
            return self._s3.deliver(events)


def build_s3_client(cfg: CollectorConfig) -> Any:
    """Create a boto3 S3 client honoring optional AWS profile and LocalStack endpoint."""
    session = (
        boto3.Session(profile_name=cfg.aws_profile, region_name=cfg.aws_region)
        if cfg.aws_profile
        else boto3.Session(region_name=cfg.aws_region)
    )
    kwargs: dict[str, Any] = {}
    if cfg.aws_endpoint_url:
        kwargs["endpoint_url"] = cfg.aws_endpoint_url
    return session.client("s3", **kwargs)


def build_transport(
    cfg: CollectorConfig,
    *,
    logger: structlog.stdlib.BoundLogger | None = None,
) -> EventTransport:
    """Construct the configured upstream transport from ``CollectorConfig``."""
    http_transport = HttpIngestTransport(
        ingest_url=cfg.ingest_url,
        api_key=cfg.ingest_api_key,
        timeout_sec=cfg.http_timeout_sec,
    )
    s3_transport: S3ColdTransport | None = None
    if cfg.s3_bucket:
        s3_transport = S3ColdTransport(
            bucket=cfg.s3_bucket,
            s3_client=build_s3_client(cfg),
        )

    if cfg.transport_mode == TransportMode.HTTP:
        return http_transport
    if cfg.transport_mode == TransportMode.S3:
        if s3_transport is None:
            raise ValueError("transport_mode='s3' requires s3_bucket to be configured")
        return s3_transport
    return HybridTransport(
        http_transport=http_transport,
        s3_transport=s3_transport,
        s3_fallback_age_sec=cfg.s3_fallback_age_sec,
        logger=logger,
    )
