from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any, Protocol

import structlog
from aiokafka import AIOKafkaConsumer
from fastapi import Request


class AlertStreamSubscriber(Protocol):
    def subscribe(self, request: Request) -> AsyncIterator[str]: ...


class KafkaAlertStreamSubscriber:
    """Streams live FocusAlertEvent JSON messages from Redpanda over Server-Sent Events."""

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        topic: str,
        heartbeat_sec: float = 15.0,
        logger: structlog.stdlib.BoundLogger | None = None,
    ) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._topic = topic
        self._heartbeat_sec = max(2.0, heartbeat_sec)
        self._logger = logger

    async def subscribe(self, request: Request) -> AsyncIterator[str]:
        yield ": connected\n\n"
        if not self._bootstrap_servers:
            # Keep connection alive cleanly with heartbeats when broker is disabled
            while not await request.is_disconnected():
                await asyncio.sleep(self._heartbeat_sec)
                yield ": heartbeat\n\n"
            return

        consumer = AIOKafkaConsumer(
            self._topic,
            bootstrap_servers=self._bootstrap_servers,
            auto_offset_reset="latest",
            enable_auto_commit=False,
        )
        try:
            await consumer.start()
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning("sse_kafka_connect_failed", error=str(exc))
            yield "event: status\ndata: {\"status\":\"degraded\"}\n\n"
            return

        last_beat = time.monotonic()
        try:
            while not await request.is_disconnected():
                batches: dict[Any, list[Any]] = await consumer.getmany(
                    timeout_ms=1000, max_records=50
                )
                sent_event = False
                for records in batches.values():
                    for rec in records:
                        raw_bytes: bytes | None = rec.value
                        if not raw_bytes:
                            continue
                        payload = raw_bytes.decode("utf-8", errors="replace").strip()
                        if payload:
                            yield f"event: alert\ndata: {payload}\n\n"
                            sent_event = True
                            last_beat = time.monotonic()

                if not sent_event and (time.monotonic() - last_beat) >= self._heartbeat_sec:
                    yield ": heartbeat\n\n"
                    last_beat = time.monotonic()
        finally:
            await consumer.stop()
