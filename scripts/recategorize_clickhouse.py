#!/usr/bin/env python3
"""Append-only ClickHouse recategorization backfill using FocusShield's canonical rules.

Reads deduplicated (`FINAL`) rows from `focus_shield.raw_activity_events` for a UTC
date range, re-evaluates `(app_name, category)` with `ActivityCategorizer` and
`IosBundleResolver`, and appends only changed rows with a fresh `ingested_at` so
`ReplacingMergeTree(ingested_at)` supersedes the older versions without heavy
`ALTER TABLE ... UPDATE` mutations.

After running this script, trigger Airflow `daily_screentime_rollup` for the same
dates so PostgreSQL serving summaries are overwritten atomically.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import clickhouse_connect

from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import CollectorConfig, load_config
from focus_shield_collector.ios_bundles import IosBundleResolver
from focus_shield_collector.logging import configure_logging

SELECT_EVENTS_SQL = """
SELECT
    event_date,
    event_id,
    batch_id,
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
WHERE event_date BETWEEN toDate(%(start_date)s) AND toDate(%(end_date)s)
ORDER BY event_date ASC, started_at ASC
"""

INSERT_COLUMNS = [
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
    "ingested_at",
]


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _reclassify_row(
    *,
    source: str,
    app_name: str,
    metadata_json: str,
    categorizer: ActivityCategorizer,
    bundle_resolver: IosBundleResolver,
) -> tuple[str, str]:
    meta = _parse_metadata(metadata_json)
    if source == "ios-screentime":
        domain = str(meta.get("domain") or "").strip()
        if domain:
            return app_name, categorizer.categorize_domain(domain).value
        bundle_id = str(meta.get("bundle_id") or "").strip()
        if bundle_id:
            resolved_app, resolved_cat = bundle_resolver.resolve(bundle_id)
            return resolved_app, resolved_cat.value
        return app_name, categorizer.categorize_app(app_name).value

    if source == "browser-ext":
        domain = str(meta.get("domain") or app_name).strip()
        return app_name, categorizer.categorize_domain(domain).value

    return app_name, categorizer.categorize_app(app_name).value


def _load_collector_config(config_path: str | None) -> CollectorConfig:
    if config_path:
        path = Path(config_path).expanduser()
        if path.exists():
            return load_config(path)
    default_path = Path("~/.focus-shield/config.toml").expanduser()
    if default_path.exists():
        return load_config(default_path)
    return CollectorConfig()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recategorize ClickHouse raw_activity_events via ReplacingMergeTree append."
    )
    parser.add_argument("--start-date", required=True, help="Inclusive UTC start date (YYYY-MM-DD)")
    parser.add_argument("--end-date", required=True, help="Inclusive UTC end date (YYYY-MM-DD)")
    parser.add_argument(
        "--config",
        default="",
        help="Optional collector config.toml path for user category overrides",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute and log transitions without inserting rows into ClickHouse",
    )
    args = parser.parse_args()

    logger = configure_logging("focus-shield-recategorize")
    cfg = _load_collector_config(args.config or None)
    categorizer = ActivityCategorizer(
        app_overrides=cfg.app_category_overrides,
        domain_overrides=cfg.domain_category_overrides,
    )
    bundle_resolver = IosBundleResolver(
        categorizer=categorizer,
        bundle_overrides=cfg.ios_bundle_overrides,
    )

    client = clickhouse_connect.get_client(
        host=os.environ.get("CLICKHOUSE_HOST", "localhost"),
        port=int(os.environ.get("CLICKHOUSE_PORT", "8123")),
        username=os.environ.get("CLICKHOUSE_USER", "focus_shield"),
        password=os.environ.get("CLICKHOUSE_PASSWORD", "focus_shield"),
        database=os.environ.get("CLICKHOUSE_DATABASE", "focus_shield"),
    )
    try:
        result = client.query(
            SELECT_EVENTS_SQL,
            parameters={"start_date": args.start_date, "end_date": args.end_date},
        )
        now_utc = datetime.now(UTC)
        rows_to_insert: list[list[Any]] = []
        transitions: Counter[str] = Counter()
        app_changes: Counter[str] = Counter()

        for row in result.result_rows:
            (
                event_date,
                event_id,
                batch_id,
                source,
                device_id,
                device_name,
                old_app_name,
                title,
                old_category,
                started_at,
                ended_at,
                duration_sec,
                metadata_json,
            ) = row

            new_app_name, new_category = _reclassify_row(
                source=str(source),
                app_name=str(old_app_name),
                metadata_json=str(metadata_json),
                categorizer=categorizer,
                bundle_resolver=bundle_resolver,
            )

            if new_app_name != old_app_name or new_category != old_category:
                transitions[f"{old_category} -> {new_category}"] += 1
                change_key = f"{old_app_name} ({old_category}) -> {new_app_name} ({new_category})"
                app_changes[change_key] += 1
                rows_to_insert.append(
                    [
                        event_date,
                        event_id,
                        batch_id,
                        source,
                        device_id,
                        device_name,
                        new_app_name,
                        title,
                        new_category,
                        started_at,
                        ended_at,
                        duration_sec,
                        metadata_json,
                        now_utc,
                    ]
                )

        if rows_to_insert and not args.dry_run:
            client.insert("raw_activity_events", rows_to_insert, column_names=INSERT_COLUMNS)

        logger.info(
            "clickhouse_recategorize_completed",
            start_date=args.start_date,
            end_date=args.end_date,
            dry_run=args.dry_run,
            rows_scanned=len(result.result_rows),
            rows_updated=len(rows_to_insert),
            transitions=dict(transitions.most_common()),
            top_app_changes=dict(app_changes.most_common(15)),
        )
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
