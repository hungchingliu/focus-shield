from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from focus_shield.contracts import ActivityCategory, RawActivityEvent


class GeneratorProfile(StrEnum):
    NORMAL = "normal"
    HEAVY_SNS = "heavy_sns"
    MIDNIGHT_CROSSOVER = "midnight_crossover"
    POISON_PILL = "poison_pill"


@dataclass(frozen=True)
class AppTemplate:
    app_name: str
    category: ActivityCategory
    titles: tuple[str, ...]
    min_sec: int
    max_sec: int
    weight_normal: int
    weight_heavy_sns: int


DEVICES: tuple[tuple[str, str], ...] = (
    ("iphone-15-pro", "iPhone 15 Pro"),
    ("macbook-pro-14", "MacBook Pro 14"),
)

APP_CATALOG: tuple[AppTemplate, ...] = (
    AppTemplate(
        app_name="Instagram",
        category=ActivityCategory.SOCIAL,
        titles=("Reels feed", "Stories browsing", "Direct messages"),
        min_sec=180,
        max_sec=1800,
        weight_normal=20,
        weight_heavy_sns=45,
    ),
    AppTemplate(
        app_name="X",
        category=ActivityCategory.SOCIAL,
        titles=("For You timeline", "Tech news threads", "Notifications"),
        min_sec=120,
        max_sec=1200,
        weight_normal=15,
        weight_heavy_sns=30,
    ),
    AppTemplate(
        app_name="YouTube",
        category=ActivityCategory.ENTERTAINMENT,
        titles=("System Design Deep Dive", "Tech Shorts", "Podcast replay"),
        min_sec=300,
        max_sec=2700,
        weight_normal=20,
        weight_heavy_sns=35,
    ),
    AppTemplate(
        app_name="VS Code",
        category=ActivityCategory.PRODUCTIVITY,
        titles=("focus-shield repo", "ClickHouse DDL review", "Pytest debugging"),
        min_sec=600,
        max_sec=3600,
        weight_normal=25,
        weight_heavy_sns=10,
    ),
    AppTemplate(
        app_name="Slack",
        category=ActivityCategory.COMMUNICATION,
        titles=("#eng-datahub", "Direct messages", "Incident triage"),
        min_sec=90,
        max_sec=900,
        weight_normal=15,
        weight_heavy_sns=10,
    ),
    AppTemplate(
        app_name="Kindle",
        category=ActivityCategory.READING,
        titles=("Designing Data-Intensive Applications", "Staff Engineer"),
        min_sec=600,
        max_sec=2400,
        weight_normal=12,
        weight_heavy_sns=5,
    ),
    AppTemplate(
        app_name="Calendar",
        category=ActivityCategory.UTILITIES,
        titles=("Weekly schedule review", "Focus block planning"),
        min_sec=60,
        max_sec=420,
        weight_normal=8,
        weight_heavy_sns=5,
    ),
)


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
    """Generate deterministic Screen Time interval events for a UTC date."""
    if count <= 0:
        raise ValueError("count must be positive")

    rng = random.Random(seed)
    weights = [
        tpl.weight_heavy_sns if profile == GeneratorProfile.HEAVY_SNS else tpl.weight_normal
        for tpl in APP_CATALOG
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
    regular_count = count - 1 if profile == GeneratorProfile.MIDNIGHT_CROSSOVER else count

    for idx in range(regular_count):
        tpl = rng.choices(APP_CATALOG, weights=weights, k=1)[0]
        device_id, device_name = rng.choice(DEVICES)
        title = rng.choice(tpl.titles)
        duration_sec = rng.randint(tpl.min_sec, tpl.max_sec)
        # Keep regular sessions strictly within [00:00:00Z, 23:59:59Z]
        max_offset = max(0, 86399 - duration_sec)
        offset_sec = rng.randint(0, max_offset)
        started_at = day_start + timedelta(seconds=offset_sec)
        ended_at = started_at + timedelta(seconds=duration_sec)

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
                metadata={
                    "profile": profile.value,
                    "seq": idx,
                    "pickups": rng.randint(1, 5),
                },
            )
        )

    if profile == GeneratorProfile.MIDNIGHT_CROSSOVER:
        # Deliberate 23:45Z -> 00:25Z session to verify ETL UTC midnight splitting
        cross_start = day_start + timedelta(hours=23, minutes=45)
        cross_end = cross_start + timedelta(minutes=40)
        events.append(
            RawActivityEvent(
                event_id=_deterministic_uuid(rng),
                source=source,
                device_id="iphone-15-pro",
                device_name="iPhone 15 Pro",
                app_name="YouTube",
                title="Late night documentary",
                category=ActivityCategory.ENTERTAINMENT,
                started_at=cross_start,
                ended_at=cross_end,
                duration_sec=2400,
                metadata={"profile": profile.value, "midnight_crossover": True},
            )
        )

    return events


def build_jsonl_lines(
    *,
    event_date: date,
    count: int,
    source: str = "ios-screentime-mock",
    profile: GeneratorProfile = GeneratorProfile.NORMAL,
    seed: int = 42,
) -> list[str]:
    """Build JSONL lines, injecting malformed rows when profile is POISON_PILL."""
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
