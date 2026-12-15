from __future__ import annotations

import gzip
from datetime import date

from focus_shield.contracts import RawActivityEvent, RawPingEvent, parse_raw_record_json
from focus_shield_generator.cli import main as cli_main
from focus_shield_generator.config import GeneratorSettings
from focus_shield_generator.mock_data import (
    ALL_SOURCES,
    GeneratorProfile,
    build_jsonl_lines,
    generate_events,
)
from focus_shield_generator.uploader import gzip_jsonl_lines, upload_batch_to_s3


class _StubS3Client:
    def __init__(self) -> None:
        self.uploads: list[dict[str, object]] = []

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str,
        ContentEncoding: str,
    ) -> object:
        self.uploads.append(
            {
                "Bucket": Bucket,
                "Key": Key,
                "Body": Body,
                "ContentType": ContentType,
                "ContentEncoding": ContentEncoding,
            }
        )
        return {"ETag": "stub"}


def test_generate_events_deterministic_with_seed() -> None:
    d = date(2026, 12, 14)
    first = generate_events(event_date=d, count=15, seed=99)
    second = generate_events(event_date=d, count=15, seed=99)
    assert len(first) == 15
    assert first == second


def test_generate_events_midnight_crossover_profile() -> None:
    d = date(2026, 12, 14)
    events = generate_events(
        event_date=d,
        count=5,
        profile=GeneratorProfile.MIDNIGHT_CROSSOVER,
        seed=42,
    )
    assert len(events) == 5
    crossers = [e for e in events if e.started_at.date() != e.ended_at.date()]
    assert len(crossers) == 1
    assert crossers[0].duration_sec == 2400


def test_build_jsonl_lines_poison_pill_includes_invalid_rows() -> None:
    lines = build_jsonl_lines(
        event_date=date(2026, 12, 14),
        count=3,
        profile=GeneratorProfile.POISON_PILL,
        seed=7,
    )
    assert len(lines) == 5
    valid_count = 0
    for line in lines:
        try:
            RawActivityEvent.model_validate_json(line)
            valid_count += 1
        except Exception:
            pass
    assert valid_count == 3


def test_upload_batch_to_s3_canonical_key_and_gzip() -> None:
    lines = build_jsonl_lines(event_date=date(2026, 12, 14), count=4, seed=42)
    payload = gzip_jsonl_lines(lines)
    stub = _StubS3Client()

    key = upload_batch_to_s3(
        s3_client=stub,
        bucket="focus-shield-raw-logs",
        source="ios-screentime-mock",
        event_date=date(2026, 12, 14),
        batch_id="batch-test-01",
        payload=payload,
    )

    assert key == "raw/ios-screentime-mock/dt=2026-12-14/batch-test-01.jsonl.gz"
    assert len(stub.uploads) == 1
    decompressed = gzip.decompress(payload).decode("utf-8").strip().splitlines()
    assert len(decompressed) == 4


def test_all_five_sources_generate_valid_records() -> None:
    assert len(ALL_SOURCES) == 5
    for src in ALL_SOURCES:
        lines = build_jsonl_lines(
            event_date=date(2026, 12, 15),
            count=5,
            source=src,
            seed=42,
        )
        assert len(lines) == 5
        for line in lines:
            if src == "chat-ping-mock":
                ping = RawPingEvent.model_validate_json(line)
                assert ping.source == src
            parsed = parse_raw_record_json(line)
            assert parsed.source == src
            if src == "chat-ping-mock":
                assert parsed.metadata["normalized_from"] == "ping"


def test_cli_source_all_dry_run_exits_zero() -> None:
    rc = cli_main(["--date", "2026-12-15", "--count", "3", "--source", "all", "--dry-run"])
    assert rc == 0


def test_generator_settings_boto3_kwargs_localstack_vs_aws_iam() -> None:
    local_cfg = GeneratorSettings(aws_endpoint_url="http://localhost:4566")
    assert local_cfg.boto3_client_kwargs() == {
        "region_name": "us-east-1",
        "endpoint_url": "http://localhost:4566",
        "aws_access_key_id": "test",
        "aws_secret_access_key": "test",
    }

    aws_iam_cfg = GeneratorSettings(
        aws_endpoint_url="",
        aws_access_key_id="",
        aws_secret_access_key="",
    )
    assert aws_iam_cfg.aws_endpoint_url is None
    assert aws_iam_cfg.boto3_client_kwargs() == {"region_name": "us-east-1"}

