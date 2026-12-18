from __future__ import annotations

import json
from typing import Any, Protocol

import psycopg2
import structlog

from focus_shield.contracts import FocusAlertEvent
from focus_shield_stream.config import StreamWorkerSettings

CREATE_FOCUS_ALERTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS focus_alerts (
    alert_id        UUID PRIMARY KEY,
    rule_id         TEXT NOT NULL,
    severity        TEXT NOT NULL,
    device_id       TEXT NOT NULL,
    device_name     TEXT NOT NULL,
    source          TEXT NOT NULL,
    title           TEXT NOT NULL,
    message         TEXT NOT NULL,
    window_sec      INTEGER NOT NULL CHECK (window_sec >= 0),
    observed_value  DOUBLE PRECISION NOT NULL CHECK (observed_value >= 0),
    threshold_value DOUBLE PRECISION NOT NULL CHECK (threshold_value >= 0),
    triggered_at    TIMESTAMPTZ NOT NULL,
    metadata_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_focus_alerts_triggered_at
    ON focus_alerts (triggered_at DESC);
CREATE INDEX IF NOT EXISTS idx_focus_alerts_device_rule
    ON focus_alerts (device_id, rule_id, triggered_at DESC);
"""

INSERT_FOCUS_ALERT_SQL = """
INSERT INTO focus_alerts (
    alert_id,
    rule_id,
    severity,
    device_id,
    device_name,
    source,
    title,
    message,
    window_sec,
    observed_value,
    threshold_value,
    triggered_at,
    metadata_json
) VALUES (
    %(alert_id)s,
    %(rule_id)s,
    %(severity)s,
    %(device_id)s,
    %(device_name)s,
    %(source)s,
    %(title)s,
    %(message)s,
    %(window_sec)s,
    %(observed_value)s,
    %(threshold_value)s,
    %(triggered_at)s,
    %(metadata_json)s::jsonb
)
ON CONFLICT (alert_id) DO NOTHING
"""


class PostgresCursorLike(Protocol):
    def execute(self, query: str, params: dict[str, Any] | None = None) -> Any: ...
    def __enter__(self) -> PostgresCursorLike: ...
    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any: ...


class PostgresConnectionLike(Protocol):
    def cursor(self) -> PostgresCursorLike: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


class PostgresAlertSink:
    """Idempotent PostgreSQL sink for persisting real-time focus_alerts."""

    def __init__(
        self,
        settings: StreamWorkerSettings,
        *,
        conn: PostgresConnectionLike | None = None,
        logger: structlog.stdlib.BoundLogger | None = None,
    ) -> None:
        self._settings = settings
        self._conn = conn
        self._logger = logger

    def _get_conn(self) -> PostgresConnectionLike:
        if self._conn is None:
            self._conn = psycopg2.connect(
                host=self._settings.postgres_host,
                port=self._settings.postgres_port,
                user=self._settings.postgres_user,
                password=self._settings.postgres_password,
                dbname=self._settings.postgres_db,
            )
        return self._conn

    def ensure_schema(self) -> None:
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(CREATE_FOCUS_ALERTS_TABLE_SQL)
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def persist_alert(self, alert: FocusAlertEvent) -> None:
        conn = self._get_conn()
        params: dict[str, Any] = {
            "alert_id": str(alert.alert_id),
            "rule_id": alert.rule_id.value,
            "severity": alert.severity.value,
            "device_id": alert.device_id,
            "device_name": alert.device_name,
            "source": alert.source,
            "title": alert.title,
            "message": alert.message,
            "window_sec": alert.window_sec,
            "observed_value": alert.observed_value,
            "threshold_value": alert.threshold_value,
            "triggered_at": alert.triggered_at,
            "metadata_json": json.dumps(alert.metadata),
        }
        try:
            with conn.cursor() as cur:
                cur.execute(INSERT_FOCUS_ALERT_SQL, params)
            conn.commit()
        except Exception:
            conn.rollback()
            if self._logger is not None:
                self._logger.exception("postgres_alert_insert_failed", alert_id=str(alert.alert_id))
            raise

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
