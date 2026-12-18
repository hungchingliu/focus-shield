from __future__ import annotations

import hmac
import json
from typing import Annotated, Protocol

import structlog
from aiokafka import AIOKafkaProducer
from fastapi import APIRouter, Header, status
from pydantic import ValidationError

from focus_shield.contracts import (
    ErrorEnvelope,
    StreamIngestRequest,
    StreamIngestResponse,
    parse_raw_record_json,
)
from focus_shield_api.config import ApiSettings
from focus_shield_api.errors import ApiError


class EventStreamProducer(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def publish_event(self, *, key: str, raw_json: str) -> int: ...


class KafkaEventProducer:
    """Thin aiokafka producer writing raw events to Redpanda keyed by device_id."""

    def __init__(self, *, bootstrap_servers: str, topic: str) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._topic = topic
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        if not self._bootstrap_servers or self._producer is not None:
            return
        producer = AIOKafkaProducer(bootstrap_servers=self._bootstrap_servers)
        await producer.start()
        self._producer = producer

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def publish_event(self, *, key: str, raw_json: str) -> int:
        if not self._bootstrap_servers:
            raise ApiError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="STREAM_BROKER_DISABLED",
                message="Kafka/Redpanda bootstrap servers are not configured.",
            )
        if self._producer is None:
            await self.start()
        assert self._producer is not None
        meta = await self._producer.send_and_wait(
            self._topic,
            key=key.encode("utf-8"),
            value=raw_json.encode("utf-8"),
        )
        return int(meta.partition)


def build_ingest_router(
    *,
    settings: ApiSettings,
    producer: EventStreamProducer,
    logger: structlog.stdlib.BoundLogger,
) -> APIRouter:
    """Isolated ingest router with zero dependency on PostgreSQL or ClickHouse."""
    router = APIRouter(tags=["Ingest (Private Plane)"])

    @router.post(
        "/v1/ingest/events",
        response_model=StreamIngestResponse,
        status_code=status.HTTP_202_ACCEPTED,
        summary="Ingest raw Screen Time or ping events into the Hot Path stream",
        description=(
            "Private-plane write endpoint (blocked with HTTP 403 on the App Plane Nginx). "
            "Validates each event against `RawActivityEvent | RawPingEvent` and publishes "
            "to Redpanda/Kafka partitioned by `device_id`."
        ),
        responses={
            400: {"model": ErrorEnvelope, "description": "Invalid raw event payload."},
            401: {"model": ErrorEnvelope, "description": "Missing or invalid X-API-Key."},
            503: {"model": ErrorEnvelope, "description": "Stream broker unavailable."},
        },
    )
    async def ingest_events(
        payload: StreamIngestRequest,
        x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    ) -> StreamIngestResponse:
        if not x_api_key or not hmac.compare_digest(x_api_key, settings.ingest_api_key):
            raise ApiError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="INVALID_API_KEY",
                message="Missing or invalid X-API-Key header.",
            )

        validated_pairs: list[tuple[str, str]] = []
        for idx, raw_item in enumerate(payload.events):
            raw_json = json.dumps(raw_item, separators=(",", ":"))
            try:
                normalized = parse_raw_record_json(raw_json)
            except (ValidationError, ValueError) as exc:
                raise ApiError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    code="INVALID_EVENT_PAYLOAD",
                    message=f"Event at index {idx} failed schema validation: {exc}",
                ) from exc
            validated_pairs.append((normalized.device_id, raw_json))

        partitions: set[int] = set()
        for device_id, raw_json in validated_pairs:
            try:
                partition = await producer.publish_event(key=device_id, raw_json=raw_json)
            except ApiError:
                raise
            except Exception as exc:
                logger.exception("stream_ingest_publish_failed", device_id=device_id)
                raise ApiError(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    code="STREAM_BROKER_UNAVAILABLE",
                    message=f"Failed to publish event to stream broker: {exc}",
                ) from exc
            partitions.add(partition)

        logger.info(
            "stream_events_ingested",
            accepted=len(validated_pairs),
            topic=settings.kafka_events_topic,
            partitions=sorted(partitions),
        )
        return StreamIngestResponse(
            accepted=len(validated_pairs),
            topic=settings.kafka_events_topic,
            partitions=sorted(partitions),
        )

    return router
