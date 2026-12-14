from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Protocol

import clickhouse_connect

from focus_shield.contracts import RawActivityEvent
from focus_shield_etl.config import EtlWorkerSettings

RAW_ACTIVITY_COLUMNS: tuple[str, ...] = (
    "event_date",
    "event_id",
    "batch_id",
    "source",
    "device_id",
    "device_name",
    "app_name",
    "title",
    "category",
    "started_at",
    "ended_at",
    "duration_sec",
    "metadata_json",
)


class EventSink(Protocol):
    def insert_events(self, events: Sequence[RawActivityEvent], batch_id: str) -> int: ...


def event_to_clickhouse_row(event: RawActivityEvent, batch_id: str) -> tuple[Any, ...]:
    return (
        event.started_at.date(),
        event.event_id,
        batch_id,
        event.source,
        event.device_id,
        event.device_name,
        event.app_name,
        event.title,
        event.category.value,
        event.started_at,
        event.ended_at,
        event.duration_sec,
        json.dumps(event.metadata, separators=(",", ":"), sort_keys=True),
    )


class ClickHouseSink:
    """Batch writer into focus_shield.raw_activity_events."""

    def __init__(self, settings: EtlWorkerSettings) -> None:
        self._database = settings.clickhouse_database
        self._table = f"{settings.clickhouse_database}.raw_activity_events"
        self._client = clickhouse_connect.get_client(
            host=settings.clickhouse_host,
            port=settings.clickhouse_port,
            username=settings.clickhouse_user,
            password=settings.clickhouse_password,
            database=settings.clickhouse_database,
        )

    def ping(self) -> None:
        self._client.command("SELECT 1")

    def insert_events(self, events: Sequence[RawActivityEvent], batch_id: str) -> int:
        if not events:
            return 0
        rows = [event_to_clickhouse_row(event, batch_id) for event in events]
        self._client.insert(
            table=self._table,
            data=rows,
            column_names=list(RAW_ACTIVITY_COLUMNS),
        )
        return len(rows)
