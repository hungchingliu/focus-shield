from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from focus_shield.contracts import ActivityCategory, RawActivityEvent, RawPingEvent
from focus_shield_generator.sources import (
    ALL_SOURCES,
    IOS_SCREENTIME_SPEC,
    AppTemplate,
    build_source_metadata,
    get_source_spec,
)


class GeneratorProfile(StrEnum):
    NORMAL = "normal"
    HEAVY_SNS = "heavy_sns"
    MIDNIGHT_CROSSOVER = "midnight_crossover"
    POISON_PILL = "poison_pill"
    REALISTIC = "realistic"


def resolve_effective_profile(
    *,
    event_date: date,
    profile: GeneratorProfile,
    count: int,
) -> GeneratorProfile:
    """Resolve REALISTIC profile into deterministic weekday/weekend traffic regimes."""
    if profile != GeneratorProfile.REALISTIC:
        return profile
    weekday = event_date.weekday()  # 0=Mon .. 6=Sun
    if weekday >= 5:
        return GeneratorProfile.HEAVY_SNS
    if weekday == 2 and count >= 2:
        return GeneratorProfile.MIDNIGHT_CROSSOVER
    return GeneratorProfile.NORMAL


def resolve_daily_count(
    *,
    event_date: date,
    base_count: int,
    profile: GeneratorProfile,
    seed: int,
) -> int:
    """Return deterministic daily event count (applies weekday/weekend variance for REALISTIC)."""
    if profile != GeneratorProfile.REALISTIC:
        return base_count
    rng = random.Random(seed ^ (event_date.toordinal() * 31))
    multiplier = rng.uniform(1.15, 1.35) if event_date.weekday() >= 5 else rng.uniform(0.80, 1.15)
    return max(1, int(round(base_count * multiplier)))


# Backward-compatible aliases for M1 consumers/tests
DEVICES = IOS_SCREENTIME_SPEC.devices
APP_CATALOG = IOS_SCREENTIME_SPEC.apps


def _deterministic_uuid(rng: random.Random) -> UUID:
    return UUID(int=rng.getrandbits(128), version=4)


def generate_events(
    *,
    event_date: date,
    count: int,
    source: str = "ios-screentime-mock",
    profile: GeneratorProfile = GeneratorProfile.NORMAL,
    seed: int = 42,
) -> list[RawActivityEvent]:
    """Generate deterministic Screen Time interval events for a UTC date and source."""
    if count <= 0:
        raise ValueError("count must be positive")

    effective_profile = resolve_effective_profile(
        event_date=event_date,
        profile=profile,
        count=count,
    )
    spec = get_source_spec(source)
    rng = random.Random(seed)
    weights = [
        (
            tpl.weight_heavy_sns
            if effective_profile == GeneratorProfile.HEAVY_SNS
            else tpl.weight_normal
        )
        for tpl in spec.apps
    ]

    day_start = datetime(
        event_date.year,
        event_date.month,
        event_date.day,
        0,
        0,
        0,
        tzinfo=UTC,
    )

    events: list[RawActivityEvent] = []
    regular_count = count - 1 if effective_profile == GeneratorProfile.MIDNIGHT_CROSSOVER else count

    for idx in range(regular_count):
        tpl: AppTemplate = rng.choices(spec.apps, weights=weights, k=1)[0]
        device_id, device_name = rng.choice(spec.devices)
        title = rng.choice(tpl.titles)
        duration_sec = rng.randint(tpl.min_sec, tpl.max_sec)
        # Keep regular sessions strictly within [00:00:00Z, 23:59:59Z]
        max_offset = max(0, 86399 - duration_sec)
        offset_sec = rng.randint(0, max_offset)
        started_at = day_start + timedelta(seconds=offset_sec)
        ended_at = started_at + timedelta(seconds=duration_sec)
        metadata = build_source_metadata(
            spec,
            tpl,
            profile=effective_profile.value,
            seq=idx,
            rng=rng,
        )

        events.append(
            RawActivityEvent(
                event_id=_deterministic_uuid(rng),
                source=source,
                device_id=device_id,
                device_name=device_name,
                app_name=tpl.app_name,
                title=title,
                category=tpl.category,
                started_at=started_at,
                ended_at=ended_at,
                duration_sec=duration_sec,
                metadata=metadata,
            )
        )

    if effective_profile == GeneratorProfile.MIDNIGHT_CROSSOVER:
        # Deliberate 23:45Z -> 00:25Z session to verify ETL UTC midnight splitting
        cross_start = day_start + timedelta(hours=23, minutes=45)
        cross_end = cross_start + timedelta(minutes=40)
        device_id, device_name = spec.devices[0]
        events.append(
            RawActivityEvent(
                event_id=_deterministic_uuid(rng),
                source=source,
                device_id=device_id,
                device_name=device_name,
                app_name="YouTube",
                title="Late night documentary",
                category=ActivityCategory.ENTERTAINMENT,
                started_at=cross_start,
                ended_at=cross_end,
                duration_sec=2400,
                metadata={"profile": effective_profile.value, "midnight_crossover": True},
            )
        )

    return events


def generate_ping_events(
    *,
    event_date: date,
    count: int,
    source: str = "chat-ping-mock",
    profile: GeneratorProfile = GeneratorProfile.NORMAL,
    seed: int = 42,
) -> list[RawPingEvent]:
    """Generate deterministic raw heartbeat/ping events for ping-based sources."""
    intervals = generate_events(
        event_date=event_date,
        count=count,
        source=source,
        profile=profile,
        seed=seed,
    )
    return [
        RawPingEvent(
            event_id=ev.event_id,
            source=ev.source,
            device_id=ev.device_id,
            device_name=ev.device_name,
            app_name=ev.app_name,
            title=ev.title,
            category=ev.category,
            observed_at=ev.started_at,
            heartbeat_sec=min(ev.duration_sec, 3600),
            metadata=ev.metadata,
        )
        for ev in intervals
    ]


def build_jsonl_lines(
    *,
    event_date: date,
    count: int,
    source: str = "ios-screentime-mock",
    profile: GeneratorProfile = GeneratorProfile.NORMAL,
    seed: int = 42,
) -> list[str]:
    """Build JSONL lines (raw pings for ping sources; malformed rows for poison_pill)."""
    spec = get_source_spec(source)
    if spec.emit_pings:
        pings = generate_ping_events(
            event_date=event_date,
            count=count,
            source=source,
            profile=profile,
            seed=seed,
        )
        lines = [ping.model_dump_json() for ping in pings]
    else:
        events = generate_events(
            event_date=event_date,
            count=count,
            source=source,
            profile=profile,
            seed=seed,
        )
        lines = [event.model_dump_json() for event in events]

    if profile == GeneratorProfile.POISON_PILL:
        lines.append("{not-valid-json")
        lines.append(
            json.dumps(
                {
                    "event_id": "550e8400-e29b-41d4-a716-446655440999",
                    "source": source,
                    "device_id": "iphone-15-pro",
                    "device_name": "iPhone 15 Pro",
                    "app_name": "Instagram",
                    "title": "Bad negative duration",
                    "category": "Social",
                    "started_at": f"{event_date.isoformat()}T10:00:00Z",
                    "ended_at": f"{event_date.isoformat()}T09:50:00Z",
                    "duration_sec": -600,
                }
            )
        )

    return lines


__all__ = [
    "ALL_SOURCES",
    "APP_CATALOG",
    "DEVICES",
    "AppTemplate",
    "GeneratorProfile",
    "build_jsonl_lines",
    "generate_events",
    "generate_ping_events",
    "resolve_daily_count",
    "resolve_effective_profile",
]
