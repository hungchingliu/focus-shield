from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from focus_shield.contracts import (
    ActivityCategory,
    AlertRuleId,
    AlertSeverity,
    FocusAlertEvent,
    RawActivityEvent,
    build_deterministic_alert_id,
)

DISTRACTION_CATEGORIES = frozenset({ActivityCategory.SOCIAL, ActivityCategory.ENTERTAINMENT})


@dataclass(frozen=True)
class AlertEngineConfig:
    """Thresholds and window sizes for real-time sliding-window alerting."""

    doomscrolling_window_sec: int = 1800
    doomscrolling_threshold_sec: int = 1200
    doomscrolling_critical_sec: int = 2400
    ping_burst_window_sec: int = 300
    ping_burst_threshold: int = 10
    ping_burst_critical: int = 20
    late_night_start_hour_utc: int = 23
    late_night_end_hour_utc: int = 6
    timezone_name: str = "Asia/Taipei"
    cooldown_sec: int = 900


class SlidingWindowAlertEngine:
    """Stateful per-device sliding-window rule evaluator with alert cooldown deduplication."""

    def __init__(self, config: AlertEngineConfig | None = None) -> None:
        self._cfg = config or AlertEngineConfig()
        try:
            self._tz: ZoneInfo | None = ZoneInfo(self._cfg.timezone_name)
        except ZoneInfoNotFoundError:
            self._tz = None
        # device_id -> deque[(event_time_utc, duration_sec, app_name)]
        self._distraction_windows: dict[str, deque[tuple[datetime, int, str]]] = defaultdict(deque)
        # device_id -> deque[(event_time_utc, app_name)]
        self._burst_windows: dict[str, deque[tuple[datetime, str]]] = defaultdict(deque)
        # (device_id, rule_id) -> last_triggered_at_utc
        self._last_fired: dict[tuple[str, AlertRuleId], datetime] = {}

    def _is_in_cooldown(self, device_id: str, rule_id: AlertRuleId, now: datetime) -> bool:
        prev = self._last_fired.get((device_id, rule_id))
        if prev is None:
            return False
        return (now - prev).total_seconds() < self._cfg.cooldown_sec

    def _record_fired(self, device_id: str, rule_id: AlertRuleId, now: datetime) -> None:
        self._last_fired[(device_id, rule_id)] = now

    def _window_bucket(self, ts: datetime) -> str:
        bucket_size = max(self._cfg.cooldown_sec, 60)
        return str(int(ts.timestamp()) // bucket_size)

    def _to_local_tz(self, ts: datetime) -> datetime:
        if self._tz is not None:
            return ts.astimezone(self._tz)
        return ts.astimezone(UTC)

    def _is_late_night(self, ts: datetime) -> bool:
        hour = self._to_local_tz(ts).hour
        start = self._cfg.late_night_start_hour_utc
        end = self._cfg.late_night_end_hour_utc
        if start > end:
            return hour >= start or hour < end
        return start <= hour < end

    def evaluate(self, event: RawActivityEvent) -> list[FocusAlertEvent]:
        """Ingest one normalized activity event and return any newly triggered alerts."""
        ts = event.ended_at.astimezone(UTC)
        device_id = event.device_id
        alerts: list[FocusAlertEvent] = []

        # 1. Doomscrolling streak (Social / Entertainment duration over rolling 30m window)
        if event.category in DISTRACTION_CATEGORIES:
            d_win = self._distraction_windows[device_id]
            d_win.append((ts, event.duration_sec, event.app_name))
            cutoff = ts - timedelta(seconds=self._cfg.doomscrolling_window_sec)
            while d_win and d_win[0][0] < cutoff:
                d_win.popleft()

            total_sec = sum(item[1] for item in d_win)
            if total_sec >= self._cfg.doomscrolling_threshold_sec and not self._is_in_cooldown(
                device_id, AlertRuleId.DOOMSCROLLING_STREAK, ts
            ):
                severity = (
                    AlertSeverity.CRITICAL
                    if total_sec >= self._cfg.doomscrolling_critical_sec
                    else AlertSeverity.WARNING
                )
                self._record_fired(device_id, AlertRuleId.DOOMSCROLLING_STREAK, ts)
                top_apps = sorted({item[2] for item in d_win})
                alerts.append(
                    FocusAlertEvent(
                        alert_id=build_deterministic_alert_id(
                            device_id=device_id,
                            rule_id=AlertRuleId.DOOMSCROLLING_STREAK,
                            window_bucket=self._window_bucket(ts),
                        ),
                        rule_id=AlertRuleId.DOOMSCROLLING_STREAK,
                        severity=severity,
                        device_id=device_id,
                        device_name=event.device_name,
                        source=event.source,
                        title="Doomscrolling streak detected",
                        message=(
                            f"{event.device_name} accumulated {total_sec / 60:.1f}m of "
                            f"Social/Entertainment in the last "
                            f"{self._cfg.doomscrolling_window_sec // 60}m "
                            f"(threshold {self._cfg.doomscrolling_threshold_sec // 60}m)."
                        ),
                        window_sec=self._cfg.doomscrolling_window_sec,
                        observed_value=float(total_sec),
                        threshold_value=float(self._cfg.doomscrolling_threshold_sec),
                        triggered_at=ts,
                        metadata={"apps": top_apps, "last_app": event.app_name},
                    )
                )

        # 2. Rapid ping / context-switch burst (rolling 5m event count)
        b_win = self._burst_windows[device_id]
        b_win.append((ts, event.app_name))
        burst_cutoff = ts - timedelta(seconds=self._cfg.ping_burst_window_sec)
        while b_win and b_win[0][0] < burst_cutoff:
            b_win.popleft()

        burst_count = len(b_win)
        if burst_count >= self._cfg.ping_burst_threshold and not self._is_in_cooldown(
            device_id, AlertRuleId.PING_BURST, ts
        ):
            severity = (
                AlertSeverity.CRITICAL
                if burst_count >= self._cfg.ping_burst_critical
                else AlertSeverity.WARNING
            )
            self._record_fired(device_id, AlertRuleId.PING_BURST, ts)
            alerts.append(
                FocusAlertEvent(
                    alert_id=build_deterministic_alert_id(
                        device_id=device_id,
                        rule_id=AlertRuleId.PING_BURST,
                        window_bucket=self._window_bucket(ts),
                    ),
                    rule_id=AlertRuleId.PING_BURST,
                    severity=severity,
                    device_id=device_id,
                    device_name=event.device_name,
                    source=event.source,
                    title="Interruption / context-switch burst",
                    message=(
                        f"{event.device_name} recorded {burst_count} rapid events in "
                        f"{self._cfg.ping_burst_window_sec // 60}m "
                        f"(threshold {self._cfg.ping_burst_threshold})."
                    ),
                    window_sec=self._cfg.ping_burst_window_sec,
                    observed_value=float(burst_count),
                    threshold_value=float(self._cfg.ping_burst_threshold),
                    triggered_at=ts,
                    metadata={"last_app": event.app_name, "source": event.source},
                )
            )

        # 3. Late-night distraction guard (Social/Entertainment during local quiet hours)
        start_local = self._to_local_tz(event.started_at)
        tz_label = self._cfg.timezone_name if self._tz is not None else "UTC"
        if (
            event.category in DISTRACTION_CATEGORIES
            and self._is_late_night(start_local)
            and not self._is_in_cooldown(device_id, AlertRuleId.LATE_NIGHT_GUARD, ts)
        ):
            severity = (
                AlertSeverity.WARNING
                if event.category == ActivityCategory.SOCIAL
                else AlertSeverity.INFO
            )
            self._record_fired(device_id, AlertRuleId.LATE_NIGHT_GUARD, ts)
            alerts.append(
                FocusAlertEvent(
                    alert_id=build_deterministic_alert_id(
                        device_id=device_id,
                        rule_id=AlertRuleId.LATE_NIGHT_GUARD,
                        window_bucket=self._window_bucket(ts),
                    ),
                    rule_id=AlertRuleId.LATE_NIGHT_GUARD,
                    severity=severity,
                    device_id=device_id,
                    device_name=event.device_name,
                    source=event.source,
                    title="Late-night screen guard triggered",
                    message=(
                        f"{event.device_name} used {event.app_name} ({event.category.value}) "
                        f"at {start_local.strftime('%H:%M')} ({tz_label}) during quiet hours."
                    ),
                    window_sec=0,
                    observed_value=float(event.duration_sec),
                    threshold_value=float(self._cfg.late_night_start_hour_utc),
                    triggered_at=ts,
                    metadata={
                        "app_name": event.app_name,
                        "category": event.category.value,
                        "timezone": tz_label,
                    },
                )
            )

        return alerts
