from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from focus_shield.contracts import RawActivityEvent


@dataclass(frozen=True)
class SpooledEvent:
    """Pending raw event stored in the local SQLite WAL durability spool."""

    row_id: int
    event_id: str
    source: str
    event_date: str
    payload_json: str
    created_at_epoch: float
    attempts: int


@dataclass(frozen=True)
class SpoolStats:
    """Summary counts for CLI status and local loopback /health reporting."""

    pending_count: int
    acked_count: int
    oldest_pending_age_sec: float


class SQLiteSpool:
    """Thread-safe local SQLite WAL buffer preventing telemetry loss when offline or EC2 is off."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS spool_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at_epoch REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_retry_at REAL NOT NULL DEFAULT 0.0,
                    last_error TEXT NOT NULL DEFAULT '',
                    acked_at_epoch REAL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_spool_pending
                ON spool_events (status, next_retry_at, id)
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS collector_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at_epoch REAL NOT NULL
                )
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def enqueue(self, events: list[RawActivityEvent]) -> int:
        """Persist validated RawActivityEvents idempotently (deduplicated by event_id)."""
        if not events:
            return 0
        now_epoch = time.time()
        inserted = 0
        with self._lock, self._conn:
            for event in events:
                payload_json = event.model_dump_json()
                event_date = event.started_at.astimezone(UTC).date().isoformat()
                cur = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO spool_events
                        (event_id, source, event_date, payload_json, created_at_epoch)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        str(event.event_id),
                        event.source,
                        event_date,
                        payload_json,
                        now_epoch,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
        return inserted

    def fetch_pending(
        self,
        *,
        limit: int = 100,
        now_epoch: float | None = None,
        ignore_backoff: bool = False,
    ) -> list[SpooledEvent]:
        """Return up to ``limit`` pending events eligible for delivery."""
        now = time.time() if now_epoch is None else now_epoch
        with self._lock:
            if ignore_backoff:
                rows = self._conn.execute(
                    """
                    SELECT id, event_id, source, event_date,
                           payload_json, created_at_epoch, attempts
                    FROM spool_events
                    WHERE status = 'pending'
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, event_id, source, event_date,
                           payload_json, created_at_epoch, attempts
                    FROM spool_events
                    WHERE status = 'pending' AND next_retry_at <= ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (now, limit),
                ).fetchall()
        return [
            SpooledEvent(
                row_id=int(r[0]),
                event_id=str(r[1]),
                source=str(r[2]),
                event_date=str(r[3]),
                payload_json=str(r[4]),
                created_at_epoch=float(r[5]),
                attempts=int(r[6]),
            )
            for r in rows
        ]

    def mark_acked(self, row_ids: list[int]) -> None:
        if not row_ids:
            return
        now_epoch = time.time()
        placeholders = ",".join("?" for _ in row_ids)
        with self._lock, self._conn:
            self._conn.execute(
                f"""
                UPDATE spool_events
                SET status = 'acked', acked_at_epoch = ?, last_error = ''
                WHERE id IN ({placeholders})
                """,
                [now_epoch, *row_ids],
            )

    def mark_failed(
        self,
        row_ids: list[int],
        *,
        error: str,
        base_backoff_sec: float = 15.0,
        max_backoff_sec: float = 300.0,
        now_epoch: float | None = None,
    ) -> None:
        if not row_ids:
            return
        now = time.time() if now_epoch is None else now_epoch
        truncated_err = error[:500]
        with self._lock, self._conn:
            for row_id in row_ids:
                row = self._conn.execute(
                    "SELECT attempts FROM spool_events WHERE id = ?",
                    (row_id,),
                ).fetchone()
                attempts = (int(row[0]) if row is not None else 0) + 1
                delay = min(max_backoff_sec, base_backoff_sec * (2 ** min(attempts - 1, 5)))
                self._conn.execute(
                    """
                    UPDATE spool_events
                    SET attempts = ?, next_retry_at = ?, last_error = ?
                    WHERE id = ?
                    """,
                    (attempts, now + delay, truncated_err, row_id),
                )

    def prune_acked(self, *, older_than_sec: int = 86400 * 7) -> int:
        cutoff = time.time() - older_than_sec
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM spool_events WHERE status = 'acked' AND acked_at_epoch < ?",
                (cutoff,),
            )
            return int(cur.rowcount)

    def stats(self, *, now_epoch: float | None = None) -> SpoolStats:
        now = time.time() if now_epoch is None else now_epoch
        with self._lock:
            pending_row = self._conn.execute(
                "SELECT COUNT(*), MIN(created_at_epoch) FROM spool_events WHERE status = 'pending'"
            ).fetchone()
            acked_row = self._conn.execute(
                "SELECT COUNT(*) FROM spool_events WHERE status = 'acked'"
            ).fetchone()

        pending_count = int(pending_row[0]) if pending_row else 0
        oldest_epoch = float(pending_row[1]) if pending_row and pending_row[1] is not None else None
        acked_count = int(acked_row[0]) if acked_row else 0
        oldest_age = max(0.0, now - oldest_epoch) if oldest_epoch is not None else 0.0
        return SpoolStats(
            pending_count=pending_count,
            acked_count=acked_count,
            oldest_pending_age_sec=round(oldest_age, 2),
        )

    def get_state(self, key: str) -> str | None:
        """Read a persisted collector watermark or state value."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM collector_state WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row[0]) if row is not None else None

    def set_state(self, key: str, value: str) -> None:
        """Upsert a persisted collector watermark or state value."""
        now_epoch = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO collector_state (key, value, updated_at_epoch)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at_epoch = excluded.updated_at_epoch
                """,
                (key, value, now_epoch),
            )

    @staticmethod
    def utc_now_iso() -> str:
        return datetime.now(tz=UTC).isoformat()
