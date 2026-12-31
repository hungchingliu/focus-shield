from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pytest

from focus_shield_airflow.rollup import (
    RollupQualityError,
    discover_dirty_dates,
    extract_clickhouse_rollups,
    prune_stale_alerts,
    resolve_target_dates,
    rollup_alerts_for_dates,
    rollup_dates_to_postgres,
    upsert_postgres_summaries,
    verify_rollup_quality,
    verify_rollup_quality_for_dates,
)
from focus_shield_airflow.sql import (
    CLICKHOUSE_APP_ROLLUP_SQL,
    CLICKHOUSE_CATEGORY_ROLLUP_SQL,
    CLICKHOUSE_DEVICE_ROLLUP_SQL,
    CLICKHOUSE_DISCOVER_DATES_SQL,
)


@dataclass
class FakeCHResult:
    column_names: Sequence[str]
    result_rows: Sequence[Sequence[Any]]


class FakeCHClient:
    def __init__(self, responses: dict[str, FakeCHResult]) -> None:
        self._responses = responses
        self.queries: list[tuple[str, Mapping[str, Any] | None]] = []

    def query(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
    ) -> FakeCHResult:
        self.queries.append((query, parameters))
        return self._responses[query]


class FakePostgresCursor:
    def __init__(
        self,
        *,
        fetchone_result: tuple[Any, ...] | None = None,
        fetchone_results: Sequence[tuple[Any, ...] | None] | None = None,
        fail_on_execute: bool = False,
        fail_on_executemany: bool = False,
    ) -> None:
        self._fetchone_result = fetchone_result
        self._fetchone_queue = list(fetchone_results) if fetchone_results is not None else None
        self._fail_on_execute = fail_on_execute
        self._fail_on_executemany = fail_on_executemany
        self.executed: list[tuple[str, Mapping[str, Any] | None]] = []
        self.executed_many: list[tuple[str, list[Mapping[str, Any]]]] = []

    def execute(self, query: str, params: Mapping[str, Any] | None = None) -> None:
        if self._fail_on_execute:
            raise RuntimeError("simulated execute error")
        self.executed.append((query, params))

    def executemany(self, query: str, vars_list: Iterable[Mapping[str, Any]]) -> None:
        if self._fail_on_executemany:
            raise RuntimeError("simulated db error")
        self.executed_many.append((query, list(vars_list)))

    def fetchone(self) -> tuple[Any, ...] | None:
        if self._fetchone_queue is not None:
            return self._fetchone_queue.pop(0) if self._fetchone_queue else None
        return self._fetchone_result

    def __enter__(self) -> FakePostgresCursor:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class FakePostgresConnection:
    def __init__(self, cursor: FakePostgresCursor) -> None:
        self._cursor = cursor
        self.committed = False
        self.rolled_back = False

    def cursor(self) -> FakePostgresCursor:
        return self._cursor

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        return None


def test_extract_clickhouse_rollups_uses_final_and_serializes_rows() -> None:
    client = FakeCHClient(
        {
            CLICKHOUSE_DEVICE_ROLLUP_SQL: FakeCHResult(
                column_names=[
                    "metric_date",
                    "device_id",
                    "device_name",
                    "total_duration_sec",
                    "session_count",
                    "unique_apps_count",
                    "top_category",
                    "top_app",
                ],
                result_rows=[
                    (
                        "2026-12-14",
                        "iphone-15-pro",
                        "iPhone 15 Pro",
                        3600,
                        4,
                        2,
                        "Social",
                        "Instagram",
                    )
                ],
            ),
            CLICKHOUSE_CATEGORY_ROLLUP_SQL: FakeCHResult(
                column_names=[
                    "metric_date",
                    "device_id",
                    "category",
                    "total_duration_sec",
                    "session_count",
                ],
                result_rows=[
                    ("2026-12-14", "iphone-15-pro", "Social", 2400, 2),
                    ("2026-12-14", "iphone-15-pro", "Entertainment", 1200, 2),
                ],
            ),
            CLICKHOUSE_APP_ROLLUP_SQL: FakeCHResult(
                column_names=[
                    "metric_date",
                    "device_id",
                    "device_name",
                    "source",
                    "app_name",
                    "category",
                    "total_duration_sec",
                    "session_count",
                    "avg_session_sec",
                    "peak_hour_utc",
                    "sample_title",
                ],
                result_rows=[
                    (
                        "2026-12-14",
                        "iphone-15-pro",
                        "iPhone 15 Pro",
                        "ios-screentime-mock",
                        "Instagram",
                        "Social",
                        2400,
                        2,
                        1200,
                        20,
                        "Reels feed",
                    ),
                ],
            ),
        }
    )

    payload = extract_clickhouse_rollups("2026-12-14", client)
    assert payload["metric_date"] == "2026-12-14"
    assert len(payload["device_rows"]) == 1
    assert payload["device_rows"][0]["top_app"] == "Instagram"
    assert len(payload["category_rows"]) == 2
    assert len(payload["app_rows"]) == 1
    assert all("FINAL" in q for q, _ in client.queries)


def test_upsert_postgres_summaries_commits_in_single_transaction() -> None:
    cursor = FakePostgresCursor()
    conn = FakePostgresConnection(cursor)
    payload = {
        "metric_date": "2026-12-14",
        "device_rows": [{"device_id": "iphone-15-pro"}],
        "category_rows": [{"category": "Social"}],
        "app_rows": [{"app_name": "Instagram"}],
    }

    counts = upsert_postgres_summaries(payload, conn)
    assert counts == {"device_rows": 1, "category_rows": 1, "app_rows": 1}
    assert conn.committed is True
    assert conn.rolled_back is False
    assert len(cursor.executed) == 3
    assert all("DELETE FROM daily_" in sql for sql, _ in cursor.executed)
    assert all(params == {"metric_date": "2026-12-14"} for _, params in cursor.executed)
    assert len(cursor.executed_many) == 3
    assert all("ON CONFLICT" in sql for sql, _ in cursor.executed_many)


def test_upsert_postgres_summaries_rolls_back_on_error() -> None:
    cursor = FakePostgresCursor(fail_on_executemany=True)
    conn = FakePostgresConnection(cursor)
    payload = {
        "metric_date": "2026-12-14",
        "device_rows": [{"device_id": "iphone-15-pro"}],
        "category_rows": [],
        "app_rows": [],
    }

    with pytest.raises(RuntimeError, match="simulated db error"):
        upsert_postgres_summaries(payload, conn)

    assert conn.committed is False
    assert conn.rolled_back is True


def test_verify_rollup_quality_passes_when_totals_match() -> None:
    cursor = FakePostgresCursor(fetchone_result=(3600, 3600, 3600, 0))
    conn = FakePostgresConnection(cursor)

    metrics = verify_rollup_quality("2026-12-14", conn)
    assert metrics == {
        "device_total": 3600,
        "category_total": 3600,
        "app_total": 3600,
        "negative_rows": 0,
    }


def test_verify_rollup_quality_raises_on_mismatch() -> None:
    cursor = FakePostgresCursor(fetchone_result=(3600, 3500, 3600, 0))
    conn = FakePostgresConnection(cursor)

    with pytest.raises(RollupQualityError, match="Duration mismatch"):
        verify_rollup_quality("2026-12-14", conn)


def test_verify_rollup_quality_raises_on_negative_rows() -> None:
    cursor = FakePostgresCursor(fetchone_result=(3600, 3600, 3600, 1))
    conn = FakePostgresConnection(cursor)

    with pytest.raises(RollupQualityError, match="negative rollup rows"):
        verify_rollup_quality("2026-12-14", conn)


def test_resolve_target_dates_all_modes() -> None:
    # Default scheduled ds
    assert resolve_target_dates({}, "2026-12-16") == ["2026-12-16"]
    # Explicit metric_date
    assert resolve_target_dates({"metric_date": "2026-12-10"}, "2026-12-16") == ["2026-12-10"]
    # N-day window ending on ds
    assert resolve_target_dates({"days": 3}, "2026-12-16") == [
        "2026-12-14",
        "2026-12-15",
        "2026-12-16",
    ]
    # Explicit start_date..end_date range
    assert resolve_target_dates(
        {"start_date": "2026-12-12", "end_date": "2026-12-14"},
        "2026-12-16",
    ) == ["2026-12-12", "2026-12-13", "2026-12-14"]

    # Auto-discover dirty dates from ClickHouse
    ch = FakeCHClient(
        {
            CLICKHOUSE_DISCOVER_DATES_SQL: FakeCHResult(
                column_names=["metric_date"],
                result_rows=[("2026-12-15",), ("2026-12-14",), ("2026-12-16",)],
            )
        }
    )
    assert resolve_target_dates(
        {"auto_discover": True, "lookback_hours": 12},
        "2026-12-16",
        ch_client=ch,
    ) == ["2026-12-14", "2026-12-15", "2026-12-16"]
    assert ch.queries[0][1] == {"lookback_hours": 12, "rollup_timezone": "Asia/Taipei"}

    # Explicit start_date / metric_date takes precedence even when auto_discover=True
    assert resolve_target_dates(
        {"auto_discover": True, "metric_date": "2026-12-10"},
        "2026-12-16",
    ) == ["2026-12-10"]
    assert resolve_target_dates(
        {"auto_discover": True, "start_date": "2026-12-12", "end_date": "2026-12-13"},
        "2026-12-16",
    ) == ["2026-12-12", "2026-12-13"]

    # Auto-discover fallback when ClickHouse has no recent partitions
    empty_ch = FakeCHClient(
        {CLICKHOUSE_DISCOVER_DATES_SQL: FakeCHResult(column_names=["metric_date"], result_rows=[])}
    )
    assert resolve_target_dates(
        {"auto_discover": True},
        "2026-12-16",
        ch_client=empty_ch,
    ) == ["2026-12-16"]


def test_resolve_target_dates_validation_errors() -> None:
    with pytest.raises(ValueError, match="must be <="):
        resolve_target_dates(
            {"start_date": "2026-12-20", "end_date": "2026-12-10"},
            "2026-12-16",
        )
    with pytest.raises(ValueError, match="between 1 and 365"):
        resolve_target_dates({"days": 0}, "2026-12-16")
    with pytest.raises(ValueError, match="ClickHouse client is required"):
        resolve_target_dates({"auto_discover": True}, "2026-12-16")
    with pytest.raises(ValueError, match="lookback_hours"):
        discover_dirty_dates(FakeCHClient({}), lookback_hours=0)


def test_batch_rollup_and_verify_multiple_dates() -> None:
    ch = FakeCHClient(
        {
            CLICKHOUSE_DEVICE_ROLLUP_SQL: FakeCHResult(
                column_names=[
                    "metric_date",
                    "device_id",
                    "device_name",
                    "total_duration_sec",
                    "session_count",
                    "unique_apps_count",
                    "top_category",
                    "top_app",
                ],
                result_rows=[
                    ("2026-12-15", "iphone-15-pro", "iPhone 15 Pro", 1200, 2, 1, "Social", "X")
                ],
            ),
            CLICKHOUSE_CATEGORY_ROLLUP_SQL: FakeCHResult(
                column_names=[
                    "metric_date",
                    "device_id",
                    "category",
                    "total_duration_sec",
                    "session_count",
                ],
                result_rows=[("2026-12-15", "iphone-15-pro", "Social", 1200, 2)],
            ),
            CLICKHOUSE_APP_ROLLUP_SQL: FakeCHResult(
                column_names=[
                    "metric_date",
                    "device_id",
                    "device_name",
                    "source",
                    "app_name",
                    "category",
                    "total_duration_sec",
                    "session_count",
                    "avg_session_sec",
                    "peak_hour_utc",
                    "sample_title",
                ],
                result_rows=[
                    (
                        "2026-12-15",
                        "iphone-15-pro",
                        "iPhone 15 Pro",
                        "ios-screentime-mock",
                        "X",
                        "Social",
                        1200,
                        2,
                        600,
                        14,
                        "For You",
                    )
                ],
            ),
        }
    )
    cursor = FakePostgresCursor(fetchone_result=(1200, 1200, 1200, 0))
    conn = FakePostgresConnection(cursor)

    summary = rollup_dates_to_postgres(["2026-12-15", "2026-12-16"], ch, conn)
    assert set(summary.keys()) == {"2026-12-15", "2026-12-16"}
    assert len(ch.queries) == 6
    assert len(cursor.executed_many) == 6
    assert conn.committed is True

    verified = verify_rollup_quality_for_dates(["2026-12-15", "2026-12-16"], conn)
    assert verified["2026-12-15"]["device_total"] == 1200
    assert verified["2026-12-16"]["negative_rows"] == 0


def test_prune_stale_alerts_deletes_old_rows_and_handles_missing_table() -> None:
    cursor = FakePostgresCursor(fetchone_results=[(True,), (14,)])
    conn = FakePostgresConnection(cursor)
    res = prune_stale_alerts(conn, retention_days=7)
    assert res == {"deleted_rows": 14, "retention_days": 7}
    assert conn.committed is True
    assert conn.rolled_back is False
    assert len(cursor.executed) == 2
    assert cursor.executed[1][1] == {"retention_days": 7}

    # Graceful skip if focus_alerts table does not exist yet
    missing_cursor = FakePostgresCursor(fetchone_results=[(False,)])
    missing_conn = FakePostgresConnection(missing_cursor)
    skipped = prune_stale_alerts(missing_conn, retention_days=7)
    assert skipped == {"deleted_rows": 0, "retention_days": 7}
    assert len(missing_cursor.executed) == 1

    # Rollback on DB failure
    err_cursor = FakePostgresCursor(fail_on_execute=True)
    err_conn = FakePostgresConnection(err_cursor)
    with pytest.raises(RuntimeError, match="simulated execute error"):
        prune_stale_alerts(err_conn, retention_days=7)
    assert err_conn.rolled_back is True
    assert err_conn.committed is False

    # Validation guard
    with pytest.raises(ValueError, match="retention_days"):
        prune_stale_alerts(conn, retention_days=0)


def test_rollup_alerts_for_dates_preserves_pruned_dates_and_rolls_up_active_dates() -> None:
    # Date 1 has 0 raw rows (already pruned) -> must NOT delete Gold summary;
    # Date 2 has 4 raw rows -> deletes & writes 2 summary rows.
    cursor = FakePostgresCursor(fetchone_results=[(True,), (0,), (4,), (2,)])
    conn = FakePostgresConnection(cursor)

    res = rollup_alerts_for_dates(
        ["2026-12-10", "2026-12-23"],
        conn,
        alert_timezone="Asia/Taipei",
    )
    assert res == {"2026-12-10": 0, "2026-12-23": 2}
    assert conn.committed is True
    delete_calls = [
        params for sql, params in cursor.executed if "DELETE FROM daily_alert_summary" in sql
    ]
    assert delete_calls == [{"metric_date": "2026-12-23"}]

    # Graceful skip when focus_alerts table does not exist yet
    missing_cursor = FakePostgresCursor(fetchone_results=[(False,)])
    missing_conn = FakePostgresConnection(missing_cursor)
    assert rollup_alerts_for_dates(["2026-12-23"], missing_conn) == {"2026-12-23": 0}
