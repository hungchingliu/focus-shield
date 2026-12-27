from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AlertSeverity(StrEnum):
    """Operational severity of a FocusShield real-time streaming alert."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertDomain(StrEnum):
    """High-level behavioral dimension for grouping alerts and mitigations."""

    ATTENTION = "attention"
    FOCUS_HYGIENE = "focus_hygiene"
    RECOVERY = "recovery"


class AlertRuleId(StrEnum):
    """Identifiers for built-in Hot Path sliding-window detection rules."""

    DOOMSCROLLING_STREAK = "doomscrolling_streak"
    PING_BURST = "ping_burst"
    LATE_NIGHT_GUARD = "late_night_guard"
    DAILY_DISTRACTION_BUDGET = "daily_distraction_budget"
    MARATHON_SCREEN_FATIGUE = "marathon_screen_fatigue"


ALERT_RULE_DOMAINS: dict[AlertRuleId, AlertDomain] = {
    AlertRuleId.DOOMSCROLLING_STREAK: AlertDomain.ATTENTION,
    AlertRuleId.DAILY_DISTRACTION_BUDGET: AlertDomain.ATTENTION,
    AlertRuleId.PING_BURST: AlertDomain.FOCUS_HYGIENE,
    AlertRuleId.LATE_NIGHT_GUARD: AlertDomain.RECOVERY,
    AlertRuleId.MARATHON_SCREEN_FATIGUE: AlertDomain.RECOVERY,
}


def get_alert_domain(rule_id: AlertRuleId | str) -> AlertDomain:
    """Resolve any known AlertRuleId (or string) to its behavioral AlertDomain."""
    try:
        enum_val = rule_id if isinstance(rule_id, AlertRuleId) else AlertRuleId(rule_id)
        return ALERT_RULE_DOMAINS.get(enum_val, AlertDomain.ATTENTION)
    except ValueError:
        return AlertDomain.ATTENTION


def build_deterministic_alert_id(
    *,
    device_id: str,
    rule_id: str,
    window_bucket: str,
) -> UUID:
    """Derive a deterministic UUIDv5 alert ID for idempotent PostgreSQL persistence."""
    return uuid5(NAMESPACE_URL, f"focus-shield:alert:{device_id}:{rule_id}:{window_bucket}")


class FocusAlertEvent(BaseModel):
    """Real-time behavioral alert emitted by the Hot Path stream Alert Engine."""

    model_config = ConfigDict(extra="forbid")

    alert_id: UUID
    rule_id: AlertRuleId
    severity: AlertSeverity
    device_id: str = Field(..., min_length=1, max_length=128)
    device_name: str = Field(..., min_length=1, max_length=128)
    source: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=256)
    message: str = Field(..., min_length=1, max_length=1024)
    window_sec: int = Field(..., ge=0)
    observed_value: float = Field(..., ge=0.0)
    threshold_value: float = Field(..., ge=0.0)
    triggered_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("triggered_at")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("triggered_at must be timezone-aware")
        return value.astimezone(UTC)


class StreamIngestRequest(BaseModel):
    """Batch request envelope accepted by POST /v1/ingest/events."""

    model_config = ConfigDict(extra="forbid")

    events: list[dict[str, Any]] = Field(..., min_length=1, max_length=500)


class StreamIngestResponse(BaseModel):
    """202 Accepted acknowledgement returned after Kafka/Redpanda publish."""

    model_config = ConfigDict(extra="forbid")

    accepted: int = Field(..., ge=1)
    topic: str = Field(..., min_length=1)
    partitions: list[int] = Field(default_factory=list)


class AlertListResponse(BaseModel):
    """Paginated/filtered alert history response for GET /v1/alerts."""

    model_config = ConfigDict(extra="forbid")

    items: list[FocusAlertEvent]
    total: int = Field(..., ge=0)
