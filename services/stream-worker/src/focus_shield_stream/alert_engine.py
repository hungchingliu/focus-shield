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
    get_alert_domain,
)

DISTRACTION_CATEGORIES = frozenset({ActivityCategory.SOCIAL, ActivityCategory.ENTERTAINMENT})
INTERRUPTION_CATEGORIES = frozenset(
    {
        ActivityCategory.SOCIAL,
        ActivityCategory.ENTERTAINMENT,
        ActivityCategory.COMMUNICATION,
    }
)


@dataclass(frozen=True)
class AlertEngineConfig:
    """Thresholds and window sizes for real-time sliding-window alerting."""

    # 1. Attention: doomscrolling streak (rolling 30m Social/Entertainment per device)
    doomscrolling_window_sec: int = 1800
    doomscrolling_threshold_sec: int = 1200
    doomscrolling_critical_sec: int = 2400

    # 2. Focus Hygiene: distraction / context-switch burst (ignores Productivity->Productivity)
    ping_burst_window_sec: int = 600
    ping_burst_threshold: int = 6
    ping_burst_critical: int = 12

    # 3. Recovery: late-night distraction guard (cumulative duration in quiet hours)
    late_night_start_hour_utc: int = 23
    late_night_end_hour_utc: int = 6
    late_night_window_sec: int = 900
    late_night_min_duration_sec: int = 180

    # 4. Attention: cross-device daily distraction budget (local calendar day)
    daily_budget_warning_sec: int = 3600
    daily_budget_critical_sec: int = 7200

    # 5. Recovery: marathon continuous screen-time fatigue (all categories)
    marathon_warning_sec: int = 5400
    marathon_critical_sec: int = 9000
    marathon_break_gap_sec: int = 300

    timezone_name: str = "Asia/Taipei"
    cooldown_sec: int = 900


class SlidingWindowAlertEngine:
    """Stateful sliding-window behavioral rule engine with cooldown deduplication."""

    def __init__(self, config: AlertEngineConfig | None = None) -> None:
        self._cfg = config or AlertEngineConfig()
        try:
            self._tz: ZoneInfo | None = ZoneInfo(self._cfg.timezone_name)
        except ZoneInfoNotFoundError:
            self._tz = None

        # device_id -> deque[(event_time_utc, duration_sec, app_name)]
        self._distraction_windows: dict[str, deque[tuple[datetime, int, str]]] = defaultdict(deque)
        # device_id -> deque[(event_time_utc, app_name)] for interruption/distraction switches
        self._burst_windows: dict[str, deque[tuple[datetime, str]]] = defaultdict(deque)
        # device_id -> last observed category (detects Productivity -> non-Productivity switches)
        self._last_category: dict[str, ActivityCategory] = {}
        # device_id -> deque[(event_time_utc, duration_sec, app_name, category)] for quiet hours
        self._late_night_windows: dict[
            str, deque[tuple[datetime, int, str, ActivityCategory]]
        ] = defaultdict(deque)
        # local_date_iso -> (total_distraction_sec, set[device_name], set[app_name])
        self._daily_distraction_sec: dict[str, int] = defaultdict(int)
        self._daily_distraction_devices: dict[str, set[str]] = defaultdict(set)
        self._daily_distraction_apps: dict[str, set[str]] = defaultdict(set)
        # (local_date_iso, AlertSeverity) already fired for daily_distraction_budget
        self._daily_budget_fired: set[tuple[str, AlertSeverity]] = set()
        # device_id -> (streak_start_utc, last_end_utc, accumulated_active_sec)
        self._marathon_streaks: dict[str, tuple[datetime, datetime, int]] = {}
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

    def _is_late_night(self, ts_local: datetime) -> bool:
        hour = ts_local.hour
        start = self._cfg.late_night_start_hour_utc
        end = self._cfg.late_night_end_hour_utc
        if start > end:
            return hour >= start or hour < end
        return start <= hour < end

    def _prune_old_daily_buckets(self, current_local_date: str) -> None:
        if len(self._daily_distraction_sec) <= 4:
            return
        for old_date in sorted(self._daily_distraction_sec.keys())[:-3]:
            if old_date != current_local_date:
                self._daily_distraction_sec.pop(old_date, None)
                self._daily_distraction_devices.pop(old_date, None)
                self._daily_distraction_apps.pop(old_date, None)
                self._daily_budget_fired = {
                    k for k in self._daily_budget_fired if k[0] != old_date
                }

    def evaluate(self, event: RawActivityEvent) -> list[FocusAlertEvent]:
        """Ingest one normalized activity event and return any newly triggered alerts."""
        ts = event.ended_at.astimezone(UTC)
        start_utc = event.started_at.astimezone(UTC)
        start_local = self._to_local_tz(start_utc)
        tz_label = self._cfg.timezone_name if self._tz is not None else "UTC"
        device_id = event.device_id
        alerts: list[FocusAlertEvent] = []

        # 1. Attention: Doomscrolling streak (Social / Entertainment over rolling 30m window)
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
                        metadata={
                            "domain": get_alert_domain(AlertRuleId.DOOMSCROLLING_STREAK).value,
                            "apps": top_apps,
                            "last_app": event.app_name,
                        },
                    )
                )

        # 2. Focus Hygiene: Distraction / context-switch burst (suppresses productive tab hops)
        prev_cat = self._last_category.get(device_id)
        is_interruption = event.category in INTERRUPTION_CATEGORIES or (
            prev_cat == ActivityCategory.PRODUCTIVITY
            and event.category != ActivityCategory.PRODUCTIVITY
        )
        self._last_category[device_id] = event.category

        if is_interruption:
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
                burst_apps = sorted({item[1] for item in b_win})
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
                        title="Distraction / context-switch burst",
                        message=(
                            f"{event.device_name} logged {burst_count} distraction/chat switches "
                            f"in {self._cfg.ping_burst_window_sec // 60}m "
                            f"(threshold {self._cfg.ping_burst_threshold})."
                        ),
                        window_sec=self._cfg.ping_burst_window_sec,
                        observed_value=float(burst_count),
                        threshold_value=float(self._cfg.ping_burst_threshold),
                        triggered_at=ts,
                        metadata={
                            "domain": get_alert_domain(AlertRuleId.PING_BURST).value,
                            "apps": burst_apps,
                            "last_app": event.app_name,
                            "source": event.source,
                        },
                    )
                )

        # 3. Recovery: Late-night distraction guard (requires >= late_night_min_duration_sec)
        if event.category in DISTRACTION_CATEGORIES and self._is_late_night(start_local):
            ln_win = self._late_night_windows[device_id]
            ln_win.append((ts, event.duration_sec, event.app_name, event.category))
            ln_cutoff = ts - timedelta(seconds=self._cfg.late_night_window_sec)
            while ln_win and ln_win[0][0] < ln_cutoff:
                ln_win.popleft()

            ln_total_sec = sum(item[1] for item in ln_win)
            if ln_total_sec >= self._cfg.late_night_min_duration_sec and not self._is_in_cooldown(
                device_id, AlertRuleId.LATE_NIGHT_GUARD, ts
            ):
                has_social = any(item[3] == ActivityCategory.SOCIAL for item in ln_win)
                severity = (
                    AlertSeverity.CRITICAL
                    if ln_total_sec >= 1200
                    else (
                        AlertSeverity.WARNING
                        if has_social or ln_total_sec >= 600
                        else AlertSeverity.INFO
                    )
                )
                self._record_fired(device_id, AlertRuleId.LATE_NIGHT_GUARD, ts)
                ln_apps = sorted({item[2] for item in ln_win})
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
                            f"{event.device_name} spent {ln_total_sec / 60:.1f}m on "
                            f"{event.app_name} ({event.category.value}) at "
                            f"{start_local.strftime('%H:%M')} ({tz_label}) during quiet hours."
                        ),
                        window_sec=self._cfg.late_night_window_sec,
                        observed_value=float(ln_total_sec),
                        threshold_value=float(self._cfg.late_night_min_duration_sec),
                        triggered_at=ts,
                        metadata={
                            "domain": get_alert_domain(AlertRuleId.LATE_NIGHT_GUARD).value,
                            "app_name": event.app_name,
                            "apps": ln_apps,
                            "category": event.category.value,
                            "timezone": tz_label,
                        },
                    )
                )

        # 4. Attention: Cross-device daily distraction budget (local calendar day)
        if event.category in DISTRACTION_CATEGORIES:
            local_day = start_local.date().isoformat()
            self._daily_distraction_sec[local_day] += event.duration_sec
            self._daily_distraction_devices[local_day].add(event.device_name)
            self._daily_distraction_apps[local_day].add(event.app_name)
            self._prune_old_daily_buckets(local_day)

            day_total = self._daily_distraction_sec[local_day]
            budget_sev: AlertSeverity | None = None
            budget_threshold = 0
            if (
                day_total >= self._cfg.daily_budget_critical_sec
                and (local_day, AlertSeverity.CRITICAL) not in self._daily_budget_fired
            ):
                budget_sev = AlertSeverity.CRITICAL
                budget_threshold = self._cfg.daily_budget_critical_sec
            elif (
                day_total >= self._cfg.daily_budget_warning_sec
                and (local_day, AlertSeverity.WARNING) not in self._daily_budget_fired
            ):
                budget_sev = AlertSeverity.WARNING
                budget_threshold = self._cfg.daily_budget_warning_sec

            if budget_sev is not None:
                self._daily_budget_fired.add((local_day, budget_sev))
                devices_list = sorted(self._daily_distraction_devices[local_day])
                apps_list = sorted(self._daily_distraction_apps[local_day])
                alerts.append(
                    FocusAlertEvent(
                        alert_id=build_deterministic_alert_id(
                            device_id="all-devices",
                            rule_id=AlertRuleId.DAILY_DISTRACTION_BUDGET,
                            window_bucket=f"{local_day}:{budget_sev.value}",
                        ),
                        rule_id=AlertRuleId.DAILY_DISTRACTION_BUDGET,
                        severity=budget_sev,
                        device_id=device_id,
                        device_name=event.device_name,
                        source=event.source,
                        title="Daily distraction budget exceeded",
                        message=(
                            f"Combined Social/Entertainment across {len(devices_list)} device(s) "
                            f"reached {day_total / 60:.0f}m on {local_day} ({tz_label}) "
                            f"(budget {budget_threshold // 60}m)."
                        ),
                        window_sec=86400,
                        observed_value=float(day_total),
                        threshold_value=float(budget_threshold),
                        triggered_at=ts,
                        metadata={
                            "domain": get_alert_domain(AlertRuleId.DAILY_DISTRACTION_BUDGET).value,
                            "local_date": local_day,
                            "devices": devices_list,
                            "apps": apps_list,
                            "last_app": event.app_name,
                            "timezone": tz_label,
                        },
                    )
                )

        # 5. Recovery: Marathon continuous screen-time fatigue (all categories)
        prev_streak = self._marathon_streaks.get(device_id)
        if prev_streak is None:
            streak_start, last_end, active_sec = start_utc, ts, event.duration_sec
        else:
            p_start, p_end, p_active = prev_streak
            gap_sec = (start_utc - p_end).total_seconds()
            if gap_sec > self._cfg.marathon_break_gap_sec:
                streak_start, last_end, active_sec = start_utc, ts, event.duration_sec
            else:
                streak_start = p_start
                last_end = max(p_end, ts)
                active_sec = p_active + event.duration_sec
        self._marathon_streaks[device_id] = (streak_start, last_end, active_sec)

        if active_sec >= self._cfg.marathon_warning_sec and not self._is_in_cooldown(
            device_id, AlertRuleId.MARATHON_SCREEN_FATIGUE, ts
        ):
            m_sev = (
                AlertSeverity.CRITICAL
                if active_sec >= self._cfg.marathon_critical_sec
                else AlertSeverity.WARNING
            )
            m_thresh = (
                self._cfg.marathon_critical_sec
                if m_sev == AlertSeverity.CRITICAL
                else self._cfg.marathon_warning_sec
            )
            self._record_fired(device_id, AlertRuleId.MARATHON_SCREEN_FATIGUE, ts)
            alerts.append(
                FocusAlertEvent(
                    alert_id=build_deterministic_alert_id(
                        device_id=device_id,
                        rule_id=AlertRuleId.MARATHON_SCREEN_FATIGUE,
                        window_bucket=self._window_bucket(ts),
                    ),
                    rule_id=AlertRuleId.MARATHON_SCREEN_FATIGUE,
                    severity=m_sev,
                    device_id=device_id,
                    device_name=event.device_name,
                    source=event.source,
                    title="Continuous screen fatigue — take a break",
                    message=(
                        f"{event.device_name} has been continuously active for "
                        f"{active_sec / 60:.0f}m without a "
                        f"{self._cfg.marathon_break_gap_sec // 60}m break "
                        f"(threshold {m_thresh // 60}m)."
                    ),
                    window_sec=active_sec,
                    observed_value=float(active_sec),
                    threshold_value=float(m_thresh),
                    triggered_at=ts,
                    metadata={
                        "domain": get_alert_domain(AlertRuleId.MARATHON_SCREEN_FATIGUE).value,
                        "last_app": event.app_name,
                        "streak_started_at": streak_start.isoformat(),
                    },
                )
            )

        return alerts
