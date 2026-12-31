from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, date, datetime
from typing import Any, Protocol
from uuid import UUID

import clickhouse_connect

from focus_shield.contracts import RawEventDrilldownItem


class DrilldownRepository(Protocol):
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...
    async def get_raw_events(
        self,
        metric_date: date,
        end_date: date | None = None,
        device_id: str | None = None,
        app_name: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RawEventDrilldownItem], int]: ...


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_metadata(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


class ClickHouseDrilldownRepository:
    """ClickHouse repository for partition-pruned raw interval drill-down."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        database: str,
        display_timezone: str = "Asia/Taipei",
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._database = database
        self._display_timezone = display_timezone
        self._client: Any = None
        self._lock = threading.Lock()

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = clickhouse_connect.get_client(
                host=self._host,
                port=self._port,
                username=self._username,
                password=self._password,
                database=self._database,
            )
        return self._client

    def _ping_sync(self) -> bool:
        with self._lock:
            try:
                client = self._get_client()
                result = client.query("SELECT 1")
                return bool(result.result_rows)
            except Exception:
                self._client = None
                return False

    async def ping(self) -> bool:
        return await asyncio.to_thread(self._ping_sync)

    def _close_sync(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    async def close(self) -> None:
        await asyncio.to_thread(self._close_sync)

    def _get_raw_events_sync(
        self,
        metric_date: date,
        end_date: date | None,
        device_id: str | None,
        app_name: str | None,
        category: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[RawEventDrilldownItem], int]:
        resolved_end = end_date if end_date is not None else metric_date
        where_clauses = [
            "event_date BETWEEN toDate(%(start_date)s) - INTERVAL 1 DAY "
            "AND toDate(%(end_date)s) + INTERVAL 1 DAY",
            "toDate(started_at, %(tz)s) BETWEEN toDate(%(start_date)s) AND toDate(%(end_date)s)",
        ]
        params: dict[str, Any] = {
            "start_date": metric_date.isoformat(),
            "end_date": resolved_end.isoformat(),
            "tz": self._display_timezone,
            "limit": limit,
            "offset": offset,
        }
        if device_id is not None:
            where_clauses.append("device_id = %(device_id)s")
            params["device_id"] = device_id
        if app_name is not None:
            where_clauses.append("app_name = %(app_name)s")
            params["app_name"] = app_name
        if category is not None:
            where_clauses.append("category = %(category)s")
            params["category"] = category

        where_sql = " AND ".join(where_clauses)
        count_sql = (
            f"SELECT count() FROM focus_shield.raw_activity_events FINAL WHERE {where_sql}"
        )
        rows_sql = f"""
            SELECT
                event_id,
                toDate(started_at, %(tz)s) AS local_event_date,
                source,
                device_id,
                device_name,
                app_name,
                title,
                category,
                started_at,
                ended_at,
                duration_sec,
                metadata_json
            FROM focus_shield.raw_activity_events FINAL
            WHERE {where_sql}
            ORDER BY started_at DESC, event_id ASC
            LIMIT %(limit)s OFFSET %(offset)s
        """

        with self._lock:
            client = self._get_client()
            total = int(client.query(count_sql, parameters=params).result_rows[0][0])
            result = client.query(rows_sql, parameters=params)

        items = [
            RawEventDrilldownItem(
                event_id=row[0] if isinstance(row[0], UUID) else UUID(str(row[0])),
                event_date=row[1],
                source=str(row[2]),
                device_id=str(row[3]),
                device_name=str(row[4]),
                app_name=str(row[5]),
                title=str(row[6]),
                category=str(row[7]),
                started_at=_ensure_utc(row[8]),
                ended_at=_ensure_utc(row[9]),
                duration_sec=int(row[10]),
                metadata=_parse_metadata(str(row[11])),
            )
            for row in result.result_rows
        ]
        return items, total

    async def get_raw_events(
        self,
        metric_date: date,
        end_date: date | None = None,
        device_id: str | None = None,
        app_name: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RawEventDrilldownItem], int]:
        return await asyncio.to_thread(
            self._get_raw_events_sync,
            metric_date,
            end_date,
            device_id,
            app_name,
            category,
            limit,
            offset,
        )
