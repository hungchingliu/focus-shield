from __future__ import annotations

import gzip
from datetime import date

import pytest

from focus_shield.contracts import RawActivityEvent, RawPingEvent, parse_raw_record_json
from focus_shield_generator import cli as cli_module
from focus_shield_generator.cli import main as cli_main
from focus_shield_generator.cli import resolve_target_dates
from focus_shield_generator.config import GeneratorSettings
from focus_shield_generator.mock_data import (
    ALL_SOURCES,
    GeneratorProfile,
    build_jsonl_lines,
    generate_events,
    resolve_daily_count,
    resolve_effective_profile,
)
from focus_shield_generator.stream_sim import (
    StreamScenario,
    build_scenario_payloads,
)
from focus_shield_generator.stream_sim import main as stream_sim_main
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


def test_resolve_target_dates_days_and_explicit_range() -> None:
    anchor = date(2026, 12, 16)
    assert resolve_target_dates(event_date=anchor) == [anchor]
    assert resolve_target_dates(event_date=anchor, days=3) == [
        date(2026, 12, 14),
        date(2026, 12, 15),
        date(2026, 12, 16),
    ]
    assert resolve_target_dates(
        event_date=anchor,
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 12),
    ) == [
        date(2026, 12, 10),
        date(2026, 12, 11),
        date(2026, 12, 12),
    ]


def test_resolve_target_dates_validation_errors() -> None:
    anchor = date(2026, 12, 16)
    with pytest.raises(ValueError, match="cannot be combined"):
        resolve_target_dates(event_date=anchor, days=5, start_date=date(2026, 12, 1))
    with pytest.raises(ValueError, match="--start-date is required"):
        resolve_target_dates(event_date=anchor, end_date=anchor)
    with pytest.raises(ValueError, match="must be <="):
        resolve_target_dates(
            event_date=anchor,
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 10),
        )
    with pytest.raises(ValueError, match="between 1 and 365"):
        resolve_target_dates(event_date=anchor, days=0)
    with pytest.raises(ValueError, match="exceeding limit"):
        resolve_target_dates(
            event_date=anchor,
            start_date=date(2025, 1, 1),
            end_date=date(2026, 12, 31),
        )


def test_realistic_profile_weekday_weekend_and_determinism() -> None:
    monday = date(2026, 12, 14)  # Mon
    wednesday = date(2026, 12, 16)  # Wed
    saturday = date(2026, 12, 19)  # Sat

    assert (
        resolve_effective_profile(
            event_date=monday, profile=GeneratorProfile.REALISTIC, count=25
        )
        == GeneratorProfile.NORMAL
    )
    assert (
        resolve_effective_profile(
            event_date=wednesday, profile=GeneratorProfile.REALISTIC, count=25
        )
        == GeneratorProfile.MIDNIGHT_CROSSOVER
    )
    assert (
        resolve_effective_profile(
            event_date=saturday, profile=GeneratorProfile.REALISTIC, count=25
        )
        == GeneratorProfile.HEAVY_SNS
    )

    wknd_a = resolve_daily_count(
        event_date=saturday, base_count=25, profile=GeneratorProfile.REALISTIC, seed=42
    )
    wknd_b = resolve_daily_count(
        event_date=saturday, base_count=25, profile=GeneratorProfile.REALISTIC, seed=42
    )
    assert wknd_a == wknd_b
    assert wknd_a >= 28

    wed_events = generate_events(
        event_date=wednesday, count=5, profile=GeneratorProfile.REALISTIC, seed=42
    )
    assert len(wed_events) == 5
    assert sum(1 for e in wed_events if e.started_at.date() != e.ended_at.date()) == 1


def test_cli_multi_day_backfill_uploads_partitioned_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubS3Client()
    monkeypatch.setattr(cli_module, "create_s3_client", lambda _settings: stub)

    rc = cli_main(
        [
            "--date",
            "2026-12-16",
            "--days",
            "4",
            "--count",
            "3",
            "--source",
            "all",
            "--profile",
            "realistic",
            "--batch-id",
            "backfill-test",
        ]
    )
    assert rc == 0
    assert len(stub.uploads) == 4 * len(ALL_SOURCES)
    keys = {str(u["Key"]) for u in stub.uploads}
    assert (
        "raw/ios-screentime-mock/dt=2026-12-13/backfill-test-20261213-ios-screentime-mock.jsonl.gz"
        in keys
    )
    assert (
        "raw/calendar-mock/dt=2026-12-16/backfill-test-20261216-calendar-mock.jsonl.gz"
        in keys
    )


def test_stream_sim_scenario_payloads_and_dry_run() -> None:
    all_records = build_scenario_payloads(StreamScenario.ALL)
    # 3 doomscrolling + 12 ping_burst + 1 late_night = 16 valid stream records
    assert len(all_records) == 16
    for _key, raw_json in all_records:
        parsed = parse_raw_record_json(raw_json)
        assert parsed.device_id == _key

    poison = build_scenario_payloads(StreamScenario.POISON_PILL)
    assert len(poison) == 1
    assert poison[0][1].startswith("{corrupt")

    assert stream_sim_main(["--scenario", "all", "--dry-run"]) == 0

