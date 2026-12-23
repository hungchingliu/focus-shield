from __future__ import annotations

import argparse
import asyncio
import json
import os
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from aiokafka import AIOKafkaProducer

from focus_shield.contracts import ActivityCategory, RawActivityEvent, RawPingEvent
from focus_shield_generator.logging import configure_logging


class StreamScenario(StrEnum):
    DOOMSCROLLING = "doomscrolling"
    PING_BURST = "ping_burst"
    LATE_NIGHT = "late_night"
    POISON_PILL = "poison_pill"
    ALL = "all"


def build_scenario_payloads(
    scenario: StreamScenario,
    *,
    now: datetime | None = None,
) -> list[tuple[str, str]]:
    """Build (device_id_key, raw_json_line) tuples for live Hot Path testing."""
    anchor = (now or datetime.now(tz=UTC)).astimezone(UTC)
    records: list[tuple[str, str]] = []

    if scenario in {StreamScenario.DOOMSCROLLING, StreamScenario.ALL}:
        # 3 rapid Social/Entertainment sessions totaling 26 min (> 20m threshold)
        apps = [
            ("Instagram", ActivityCategory.SOCIAL, "Reels marathon", 540),
            ("YouTube", ActivityCategory.ENTERTAINMENT, "Shorts rabbit hole", 480),
            ("Instagram", ActivityCategory.SOCIAL, "Stories & Explore", 540),
        ]
        cursor = anchor - timedelta(minutes=26)
        for app_name, cat, title, dur in apps:
            ev = RawActivityEvent(
                event_id=uuid4(),
                source="ios-screentime-mock",
                device_id="iphone-15-pro",
                device_name="iPhone 15 Pro",
                app_name=app_name,
                title=title,
                category=cat,
                started_at=cursor,
                ended_at=cursor + timedelta(seconds=dur),
                duration_sec=dur,
                metadata={"simulated_scenario": "doomscrolling"},
            )
            records.append((ev.device_id, ev.model_dump_json()))
            cursor = ev.ended_at

    if scenario in {StreamScenario.PING_BURST, StreamScenario.ALL}:
        # 12 rapid Slack pings within 2 minutes (> 10 events / 5m threshold)
        start = anchor - timedelta(seconds=120)
        for idx in range(12):
            ping = RawPingEvent(
                event_id=uuid4(),
                source="chat-ping-mock",
                device_id="macbook-pro-14",
                device_name="MacBook Pro 14",
                app_name="Slack",
                title=f"#alerts burst ping #{idx + 1}",
                category=ActivityCategory.COMMUNICATION,
                observed_at=start + timedelta(seconds=idx * 8),
                heartbeat_sec=15,
                metadata={"simulated_scenario": "ping_burst", "seq": idx},
            )
            records.append((ping.device_id, ping.model_dump_json()))

    if scenario in {StreamScenario.LATE_NIGHT, StreamScenario.ALL}:
        # Late-night 23:35 local quiet-hour Social session (defaults to Asia/Taipei -> 15:35 UTC)
        tz_name = os.environ.get("ALERT_TIMEZONE", "Asia/Taipei")
        local_tz = ZoneInfo(tz_name)
        late_start = (
            anchor.astimezone(local_tz)
            .replace(hour=23, minute=35, second=0, microsecond=0)
            .astimezone(UTC)
        )
        late_ev = RawActivityEvent(
            event_id=uuid4(),
            source="ios-screentime-mock",
            device_id="ipad-air",
            device_name="iPad Air",
            app_name="Threads",
            title="Late night timeline scroll",
            category=ActivityCategory.SOCIAL,
            started_at=late_start,
            ended_at=late_start + timedelta(minutes=8),
            duration_sec=480,
            metadata={"simulated_scenario": "late_night", "timezone": tz_name},
        )
        records.append((late_ev.device_id, late_ev.model_dump_json()))

    if scenario == StreamScenario.POISON_PILL:
        records.append(("poison-device", "{corrupt-stream-payload-not-json"))

    return records


def send_via_api(
    *,
    api_url: str,
    api_key: str,
    records: list[tuple[str, str]],
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """POST validated JSON records to private /v1/ingest/events endpoint."""
    events: list[dict[str, Any]] = [json.loads(raw) for _, raw in records]
    body = json.dumps({"events": events}).encode("utf-8")
    url = f"{api_url.rstrip('/')}/v1/ingest/events"
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-API-Key": api_key,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return dict(json.loads(resp.read().decode("utf-8")))


async def send_via_kafka(
    *,
    bootstrap_servers: str,
    topic: str,
    records: list[tuple[str, str]],
) -> list[int]:
    """Produce records directly to Redpanda/Kafka keyed by device_id."""
    producer = AIOKafkaProducer(bootstrap_servers=bootstrap_servers)
    await producer.start()
    partitions: set[int] = set()
    try:
        for key, raw_json in records:
            meta = await producer.send_and_wait(
                topic,
                key=key.encode("utf-8"),
                value=raw_json.encode("utf-8"),
            )
            partitions.add(int(meta.partition))
    finally:
        await producer.stop()
    return sorted(partitions)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="focus-shield-stream-sim",
        description="Simulate live Screen Time & ping bursts into the M7 Hot Path stream.",
    )
    parser.add_argument(
        "--scenario",
        type=StreamScenario,
        choices=list(StreamScenario),
        default=StreamScenario.ALL,
        help="Live burst scenario to simulate (default: all).",
    )
    parser.add_argument(
        "--target",
        choices=["api", "kafka"],
        default="api",
        help="Delivery target: private FastAPI /v1/ingest/events or direct Redpanda/Kafka.",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("FOCUS_SHIELD_API_URL", "http://localhost:8000"),
        help="Private FastAPI base URL (default: http://localhost:8000).",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("INGEST_API_KEY", "focus-shield-ingest-dev-key"),
        help="X-API-Key for POST /v1/ingest/events.",
    )
    parser.add_argument(
        "--bootstrap-servers",
        default=os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:19092"),
        help="Redpanda/Kafka bootstrap servers when --target kafka.",
    )
    parser.add_argument(
        "--topic",
        default=os.environ.get("KAFKA_EVENTS_TOPIC", "focus_shield.events"),
        help="Target Kafka topic when --target kafka.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build scenario payloads without sending.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logger = configure_logging().bind(source="stream-sim", batch_id=args.scenario.value)
    records = build_scenario_payloads(args.scenario)

    if args.dry_run:
        logger.info(
            "stream_sim_dry_run",
            scenario=args.scenario.value,
            record_count=len(records),
        )
        return 0

    if args.target == "api":
        if args.scenario == StreamScenario.POISON_PILL:
            logger.error(
                "poison_pill_requires_kafka_target",
                hint="Use --target kafka to inject raw malformed bytes past API validation.",
            )
            return 2
        result = send_via_api(api_url=args.api_url, api_key=args.api_key, records=records)
        logger.info(
            "stream_sim_sent_api",
            scenario=args.scenario.value,
            api_url=args.api_url,
            accepted=result.get("accepted"),
            topic=result.get("topic"),
            partitions=result.get("partitions"),
        )
        return 0

    partitions = asyncio.run(
        send_via_kafka(
            bootstrap_servers=args.bootstrap_servers,
            topic=args.topic,
            records=records,
        )
    )
    logger.info(
        "stream_sim_sent_kafka",
        scenario=args.scenario.value,
        bootstrap_servers=args.bootstrap_servers,
        topic=args.topic,
        record_count=len(records),
        partitions=partitions,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
