from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
from uuid import uuid4

from focus_shield_generator.config import GeneratorSettings
from focus_shield_generator.logging import configure_logging
from focus_shield_generator.mock_data import ALL_SOURCES, GeneratorProfile, build_jsonl_lines
from focus_shield_generator.uploader import (
    create_s3_client,
    gzip_jsonl_lines,
    upload_batch_to_s3,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="focus-shield-generate",
        description="Generate deterministic Screen Time mock logs and upload to S3.",
    )
    parser.add_argument(
        "--date",
        dest="event_date",
        type=date.fromisoformat,
        default=datetime.now(tz=UTC).date(),
        help="Target UTC date (YYYY-MM-DD). Defaults to today UTC.",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=25,
        help="Number of valid events to generate per source (default: 25).",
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
        help="Traffic profile (normal, heavy_sns, midnight_crossover, poison_pill).",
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
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    settings = GeneratorSettings()
    base_batch_id = (
        args.batch_id
        or f"batch-{datetime.now(tz=UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    )

    target_sources = list(ALL_SOURCES) if args.source == "all" else [str(args.source)]
    s3_client = None if args.dry_run else create_s3_client(settings)

    for idx, src in enumerate(target_sources):
        batch_id = f"{base_batch_id}-{src}" if len(target_sources) > 1 else base_batch_id
        src_seed = args.seed + idx * 1000
        logger = configure_logging().bind(batch_id=batch_id, source=src)

        if args.corrupt_gzip:
            payload = b"this-is-intentionally-corrupt-gzip-payload"
            line_count = 0
        else:
            lines = build_jsonl_lines(
                event_date=args.event_date,
                count=args.count,
                source=src,
                profile=args.profile,
                seed=src_seed,
            )
            payload = gzip_jsonl_lines(lines)
            line_count = len(lines)

        if args.dry_run:
            logger.info(
                "batch_generated_dry_run",
                event_date=args.event_date.isoformat(),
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
            event_date=args.event_date,
            batch_id=batch_id,
            payload=payload,
        )
        logger.info(
            "batch_uploaded",
            bucket=settings.s3_bucket,
            s3_key=key,
            event_date=args.event_date.isoformat(),
            profile=args.profile.value,
            record_count=line_count,
            payload_bytes=len(payload),
            corrupt_gzip=args.corrupt_gzip,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
