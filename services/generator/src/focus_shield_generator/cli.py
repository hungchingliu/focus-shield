from __future__ import annotations

import argparse
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from focus_shield_generator.config import GeneratorSettings
from focus_shield_generator.logging import configure_logging
from focus_shield_generator.mock_data import (
    ALL_SOURCES,
    GeneratorProfile,
    build_jsonl_lines,
    resolve_daily_count,
)
from focus_shield_generator.uploader import (
    create_s3_client,
    gzip_jsonl_lines,
    upload_batch_to_s3,
)

MAX_BACKFILL_DAYS = 365


def resolve_target_dates(
    *,
    event_date: date,
    days: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[date]:
    """Resolve CLI date flags into an ordered inclusive list of UTC dates."""
    if start_date is not None or end_date is not None:
        if days is not None:
            raise ValueError("--days cannot be combined with --start-date or --end-date")
        if start_date is None:
            raise ValueError("--start-date is required when --end-date is specified")
        resolved_end = end_date or event_date
        if start_date > resolved_end:
            raise ValueError(
                f"--start-date ({start_date.isoformat()}) must be <= "
                f"--end-date ({resolved_end.isoformat()})"
            )
        span = (resolved_end - start_date).days + 1
        if span > MAX_BACKFILL_DAYS:
            raise ValueError(
                f"Date range spans {span} days, exceeding limit of {MAX_BACKFILL_DAYS} days"
            )
        return [start_date + timedelta(days=offset) for offset in range(span)]

    resolved_days = 1 if days is None else days
    if resolved_days < 1 or resolved_days > MAX_BACKFILL_DAYS:
        raise ValueError(f"--days must be between 1 and {MAX_BACKFILL_DAYS}")
    first_date = event_date - timedelta(days=resolved_days - 1)
    return [first_date + timedelta(days=offset) for offset in range(resolved_days)]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="focus-shield-generate",
        description="Generate deterministic Screen Time mock logs and upload to S3.",
    )
    parser.add_argument(
        "--date",
        dest="event_date",
        type=date.fromisoformat,
        default=datetime.now(tz=UTC).date(),
        help=(
            "Target UTC date (YYYY-MM-DD), or window end date when used with --days. "
            "Defaults to today UTC."
        ),
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Number of consecutive UTC days ending on --date to backfill (1-365).",
    )
    parser.add_argument(
        "--start-date",
        dest="start_date",
        type=date.fromisoformat,
        default=None,
        help="Inclusive UTC start date (YYYY-MM-DD) for explicit multi-day backfill.",
    )
    parser.add_argument(
        "--end-date",
        dest="end_date",
        type=date.fromisoformat,
        default=None,
        help=(
            "Inclusive UTC end date (YYYY-MM-DD) for explicit multi-day backfill "
            "(defaults to --date)."
        ),
    )
    parser.add_argument(
        "--count",
        type=int,
        default=25,
        help="Base number of valid events to generate per source per day (default: 25).",
    )
    parser.add_argument(
        "--source",
        default="ios-screentime-mock",
        help=(
            "Logical source name or 'all' for all 5 sources "
            f"({', '.join(ALL_SOURCES)}). Default: ios-screentime-mock."
        ),
    )
    parser.add_argument(
        "--profile",
        type=GeneratorProfile,
        choices=list(GeneratorProfile),
        default=GeneratorProfile.NORMAL,
        help="Traffic profile (normal, heavy_sns, midnight_crossover, poison_pill, realistic).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic PRNG seed (default: 42).",
    )
    parser.add_argument(
        "--batch-id",
        default=None,
        help="Explicit batch_id (defaults to batch-<UTC timestamp>-<short uuid>).",
    )
    parser.add_argument(
        "--corrupt-gzip",
        action="store_true",
        help="Upload intentionally corrupt non-gzip bytes to exercise SQS DLQ routing.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and compress payload without uploading to S3.",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return _build_parser().parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        target_dates = resolve_target_dates(
            event_date=args.event_date,
            days=args.days,
            start_date=args.start_date,
            end_date=args.end_date,
        )
    except ValueError as exc:
        parser.error(str(exc))

    settings = GeneratorSettings()
    base_batch_id = (
        args.batch_id
        or f"batch-{datetime.now(tz=UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    )

    target_sources = list(ALL_SOURCES) if args.source == "all" else [str(args.source)]
    s3_client = None if args.dry_run else create_s3_client(settings)

    batches_processed = 0
    total_records = 0

    for day_idx, target_date in enumerate(target_dates):
        for src_idx, src in enumerate(target_sources):
            if len(target_dates) == 1:
                batch_id = f"{base_batch_id}-{src}" if len(target_sources) > 1 else base_batch_id
            else:
                batch_id = f"{base_batch_id}-{target_date.strftime('%Y%m%d')}-{src}"

            src_seed = args.seed + day_idx * 100_000 + src_idx * 1000
            logger = configure_logging().bind(batch_id=batch_id, source=src)

            if args.corrupt_gzip:
                payload = b"this-is-intentionally-corrupt-gzip-payload"
                line_count = 0
            else:
                daily_count = resolve_daily_count(
                    event_date=target_date,
                    base_count=args.count,
                    profile=args.profile,
                    seed=src_seed,
                )
                lines = build_jsonl_lines(
                    event_date=target_date,
                    count=daily_count,
                    source=src,
                    profile=args.profile,
                    seed=src_seed,
                )
                payload = gzip_jsonl_lines(lines)
                line_count = len(lines)

            batches_processed += 1
            total_records += line_count

            if args.dry_run:
                logger.info(
                    "batch_generated_dry_run",
                    event_date=target_date.isoformat(),
                    profile=args.profile.value,
                    record_count=line_count,
                    payload_bytes=len(payload),
                )
                continue

            assert s3_client is not None
            key = upload_batch_to_s3(
                s3_client=s3_client,
                bucket=settings.s3_bucket,
                source=src,
                event_date=target_date,
                batch_id=batch_id,
                payload=payload,
            )
            logger.info(
                "batch_uploaded",
                bucket=settings.s3_bucket,
                s3_key=key,
                event_date=target_date.isoformat(),
                profile=args.profile.value,
                record_count=line_count,
                payload_bytes=len(payload),
                corrupt_gzip=args.corrupt_gzip,
            )

    if len(target_dates) > 1:
        summary_logger = configure_logging().bind(batch_id=base_batch_id, source=str(args.source))
        summary_logger.info(
            "backfill_completed",
            start_date=target_dates[0].isoformat(),
            end_date=target_dates[-1].isoformat(),
            days=len(target_dates),
            sources=len(target_sources),
            batches_processed=batches_processed,
            total_records=total_records,
            dry_run=args.dry_run,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
