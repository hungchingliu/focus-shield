from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ActivityCategory(StrEnum):
    SOCIAL = "Social"
    ENTERTAINMENT = "Entertainment"
    PRODUCTIVITY = "Productivity"
    COMMUNICATION = "Communication"
    READING = "Reading"
    UTILITIES = "Utilities"
    OTHER = "Other"


class RawActivityEvent(BaseModel):
    """Canonical Screen Time activity interval event (SPEC.md Section 3.1)."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    source: str = Field(min_length=1, max_length=128)
    device_id: str = Field(min_length=1, max_length=128)
    device_name: str = Field(min_length=1, max_length=256)
    app_name: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=512)
    category: ActivityCategory
    started_at: datetime
    ended_at: datetime
    duration_sec: int = Field(gt=0, le=86400)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("started_at", "ended_at")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _validate_interval(self) -> RawActivityEvent:
        if self.ended_at <= self.started_at:
            raise ValueError("ended_at must be strictly greater than started_at")
        expected = round((self.ended_at - self.started_at).total_seconds())
        if abs(self.duration_sec - expected) > 1:
            raise ValueError(
                f"duration_sec ({self.duration_sec}) must match "
                f"ended_at - started_at ({expected}s)"
            )
        return self


def split_event_at_utc_midnight(event: RawActivityEvent) -> list[RawActivityEvent]:
    """Deterministically split an interval across UTC 00:00:00 boundaries.

    If the event stays within a single UTC calendar day (including ending at
    exact 00:00:00Z of the following day), it is returned unchanged.
    Otherwise, each daily segment receives a deterministic uuid5 derived from
    ``event.event_id`` and its segment index so retries stay idempotent.
    """
    next_midnight = datetime.combine(
        event.started_at.date() + timedelta(days=1),
        time.min,
        tzinfo=UTC,
    )
    if event.ended_at <= next_midnight:
        return [event]

    segments: list[RawActivityEvent] = []
    cursor = event.started_at
    segment_idx = 0

    while cursor < event.ended_at:
        boundary = datetime.combine(
            cursor.date() + timedelta(days=1),
            time.min,
            tzinfo=UTC,
        )
        seg_end = min(event.ended_at, boundary)
        seg_duration = round((seg_end - cursor).total_seconds())
        if seg_duration > 0:
            seg_id = uuid5(NAMESPACE_URL, f"{event.event_id}:{segment_idx}")
            segments.append(
                event.model_copy(
                    update={
                        "event_id": seg_id,
                        "started_at": cursor,
                        "ended_at": seg_end,
                        "duration_sec": seg_duration,
                    }
                )
            )
            segment_idx += 1
        cursor = seg_end

    return segments if segments else [event]


class RawPingEvent(BaseModel):
    """Raw heartbeat/ping event emitted by ping-based sources (e.g., chat-ping-mock)."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    source: str = Field(min_length=1, max_length=128)
    device_id: str = Field(min_length=1, max_length=128)
    device_name: str = Field(min_length=1, max_length=256)
    app_name: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=512)
    category: ActivityCategory
    observed_at: datetime
    heartbeat_sec: int = Field(gt=0, le=3600)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("observed_at")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamp must be timezone-aware")
        return value.astimezone(UTC)


def normalize_ping_to_interval(ping: RawPingEvent) -> RawActivityEvent:
    """Normalize a RawPingEvent into a canonical RawActivityEvent interval."""
    ended_at = ping.observed_at + timedelta(seconds=ping.heartbeat_sec)
    merged_metadata = {**ping.metadata, "normalized_from": "ping"}
    return RawActivityEvent(
        event_id=ping.event_id,
        source=ping.source,
        device_id=ping.device_id,
        device_name=ping.device_name,
        app_name=ping.app_name,
        title=ping.title,
        category=ping.category,
        started_at=ping.observed_at,
        ended_at=ended_at,
        duration_sec=ping.heartbeat_sec,
        metadata=merged_metadata,
    )


def parse_raw_record_json(raw_json: str) -> RawActivityEvent:
    """Parse either a canonical interval JSON record or a raw ping JSON record."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return RawActivityEvent.model_validate_json(raw_json)

    if isinstance(parsed, dict) and "observed_at" in parsed:
        ping = RawPingEvent.model_validate(parsed)
        return normalize_ping_to_interval(ping)

    return RawActivityEvent.model_validate(parsed)

