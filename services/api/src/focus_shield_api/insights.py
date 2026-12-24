from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from focus_shield.contracts import (
    AlertDomain,
    AlertRuleId,
    AlertRuleSummary,
    AlertTrendPoint,
    AlertTrendsResponse,
    CategoryBreakdownItem,
    DailyTrendPoint,
    FocusInsightsResponse,
    FocusScoreBreakdown,
    MitigationPriority,
    MitigationRecommendation,
    get_alert_domain,
)

RULE_LABELS: dict[str, str] = {
    AlertRuleId.DOOMSCROLLING_STREAK.value: "Doomscrolling Streak",
    AlertRuleId.PING_BURST.value: "Distraction Switch Burst",
    AlertRuleId.LATE_NIGHT_GUARD.value: "Late-Night Guard",
    AlertRuleId.DAILY_DISTRACTION_BUDGET.value: "Daily Distraction Budget",
    AlertRuleId.MARATHON_SCREEN_FATIGUE.value: "Continuous Screen Fatigue",
}

PRODUCTIVE_CATEGORIES = frozenset({"Productivity", "Reading"})
DISTRACTION_CATEGORIES = frozenset({"Social", "Entertainment"})


@dataclass(frozen=True)
class AlertSummaryRow:
    """Normalized daily alert rollup row (from daily_alert_summary or live focus_alerts)."""

    metric_date: date
    device_id: str
    device_name: str
    rule_id: str
    severity: str
    alert_count: int
    avg_observed_value: float
    max_observed_value: float
    peak_hour_local: int
    top_app: str


def _format_hour_window(hour: int | None) -> str | None:
    if hour is None:
        return None
    next_hour = (hour + 1) % 24
    return f"{hour:02d}:00–{next_hour:02d}:00 (UTC+8)"


def _score_to_grade(score: int) -> str:
    if score >= 90:
        return "A+"
    if score >= 82:
        return "A"
    if score >= 72:
        return "B"
    if score >= 60:
        return "C"
    if score >= 45:
        return "D"
    return "F"


def build_alert_trends(
    *,
    start_date: date,
    end_date: date,
    device_id: str | None,
    current_rows: Sequence[AlertSummaryRow],
    prev_rows: Sequence[AlertSummaryRow],
) -> AlertTrendsResponse:
    """Assemble zero-filled daily alert trend points, period delta, and per-rule rollups."""
    day_buckets: dict[date, dict[str, int]] = {}
    span_days = (end_date - start_date).days + 1
    for offset in range(span_days):
        d = start_date + timedelta(days=offset)
        day_buckets[d] = {
            "total_alerts": 0,
            "doomscrolling_count": 0,
            "ping_burst_count": 0,
            "late_night_count": 0,
            "daily_budget_count": 0,
            "marathon_fatigue_count": 0,
            "critical_count": 0,
            "warning_count": 0,
            "info_count": 0,
        }

    overall_hours: Counter[int] = Counter()
    rule_counts: Counter[str] = Counter()
    rule_sev: dict[str, Counter[str]] = defaultdict(Counter)
    rule_hours: dict[str, Counter[int]] = defaultdict(Counter)
    rule_apps: dict[str, Counter[str]] = defaultdict(Counter)
    rule_devices: dict[str, Counter[str]] = defaultdict(Counter)

    total_alerts = 0
    for row in current_rows:
        if row.metric_date not in day_buckets or row.alert_count <= 0:
            continue
        cnt = row.alert_count
        total_alerts += cnt
        bucket = day_buckets[row.metric_date]
        bucket["total_alerts"] += cnt

        if row.rule_id == AlertRuleId.DOOMSCROLLING_STREAK.value:
            bucket["doomscrolling_count"] += cnt
        elif row.rule_id == AlertRuleId.PING_BURST.value:
            bucket["ping_burst_count"] += cnt
        elif row.rule_id == AlertRuleId.LATE_NIGHT_GUARD.value:
            bucket["late_night_count"] += cnt
        elif row.rule_id == AlertRuleId.DAILY_DISTRACTION_BUDGET.value:
            bucket["daily_budget_count"] += cnt
        elif row.rule_id == AlertRuleId.MARATHON_SCREEN_FATIGUE.value:
            bucket["marathon_fatigue_count"] += cnt

        if row.severity == "critical":
            bucket["critical_count"] += cnt
        elif row.severity == "warning":
            bucket["warning_count"] += cnt
        else:
            bucket["info_count"] += cnt

        overall_hours[row.peak_hour_local] += cnt
        rule_counts[row.rule_id] += cnt
        rule_sev[row.rule_id][row.severity] += cnt
        rule_hours[row.rule_id][row.peak_hour_local] += cnt
        if row.top_app:
            rule_apps[row.rule_id][row.top_app] += cnt
        if row.device_name:
            rule_devices[row.rule_id][row.device_name] += cnt

    prev_total = sum(max(0, r.alert_count) for r in prev_rows)
    delta_pct: float | None = None
    if prev_total > 0:
        delta_pct = round(((total_alerts - prev_total) / prev_total) * 100.0, 1)

    peak_hour_local: int | None = (
        overall_hours.most_common(1)[0][0] if overall_hours else None
    )

    items = [
        AlertTrendPoint(metric_date=d, **day_buckets[d])
        for d in sorted(day_buckets.keys())
    ]

    by_rule: list[AlertRuleSummary] = []
    for rule_id, cnt in rule_counts.most_common():
        share = round((cnt / total_alerts) * 100.0, 1) if total_alerts > 0 else 0.0
        top_hour = rule_hours[rule_id].most_common(1)[0][0] if rule_hours[rule_id] else None
        top_app = rule_apps[rule_id].most_common(1)[0][0] if rule_apps[rule_id] else ""
        top_device = (
            rule_devices[rule_id].most_common(1)[0][0] if rule_devices[rule_id] else ""
        )
        by_rule.append(
            AlertRuleSummary(
                rule_id=rule_id,
                domain=get_alert_domain(rule_id),
                label=RULE_LABELS.get(rule_id, rule_id.replace("_", " ").title()),
                count=cnt,
                share_pct=share,
                critical_count=rule_sev[rule_id]["critical"],
                warning_count=rule_sev[rule_id]["warning"],
                info_count=rule_sev[rule_id]["info"],
                peak_hour_local=top_hour,
                top_app=top_app,
                top_device=top_device,
            )
        )

    return AlertTrendsResponse(
        start_date=start_date,
        end_date=end_date,
        device_id=device_id,
        total_alerts=total_alerts,
        prev_period_alerts=prev_total,
        delta_pct=delta_pct,
        peak_hour_local=peak_hour_local,
        items=items,
        by_rule=by_rule,
    )


def build_focus_insights(
    *,
    start_date: date,
    end_date: date,
    device_id: str | None,
    daily_trends: Sequence[DailyTrendPoint],
    categories: Sequence[CategoryBreakdownItem],
    alert_trends: AlertTrendsResponse,
    alert_rows: Sequence[AlertSummaryRow],
) -> FocusInsightsResponse:
    """Compute transparent Focus Health Score (0-100) and evidence-backed mitigations."""
    total_sec = sum(c.total_duration_sec for c in categories)
    prod_sec = sum(c.total_duration_sec for c in categories if c.category in PRODUCTIVE_CATEGORIES)
    dist_sec = sum(c.total_duration_sec for c in categories if c.category in DISTRACTION_CATEGORIES)

    productive_share = round((prod_sec / total_sec) * 100.0, 1) if total_sec > 0 else 0.0
    distraction_share = round((dist_sec / total_sec) * 100.0, 1) if total_sec > 0 else 0.0

    active_days = len({pt.metric_date for pt in daily_trends if pt.total_duration_sec > 0})
    if active_days == 0 and alert_trends.total_alerts > 0:
        active_days = len({pt.metric_date for pt in alert_trends.items if pt.total_alerts > 0})
    denom_days = max(active_days, 1)

    critical_total = sum(pt.critical_count for pt in alert_trends.items)
    warning_total = sum(pt.warning_count for pt in alert_trends.items)
    info_total = sum(pt.info_count for pt in alert_trends.items)
    late_night_total = sum(pt.late_night_count for pt in alert_trends.items)

    raw_penalty = (critical_total * 9.0 + warning_total * 4.0 + info_total * 1.0) / denom_days
    alert_penalty = min(45, int(round(raw_penalty)))

    if total_sec > 0:
        balance_base = 75.0 + 0.35 * (productive_share - distraction_share)
        balance_clamped = max(30.0, min(100.0, balance_base))
    else:
        balance_clamped = 85.0

    score = max(0, min(100, int(round(balance_clamped)) - alert_penalty))
    health = FocusScoreBreakdown(
        score=score,
        grade=_score_to_grade(score),
        productive_share_pct=productive_share,
        distraction_share_pct=distraction_share,
        alert_penalty=alert_penalty,
        late_night_alerts=late_night_total,
        active_days=active_days,
    )

    # Collect per-rule apps, devices, and observed value stats for concrete evidence text
    apps_by_rule: dict[str, Counter[str]] = defaultdict(Counter)
    devices_by_rule: dict[str, Counter[str]] = defaultdict(Counter)
    max_obs_by_rule: dict[str, float] = defaultdict(float)
    for r in alert_rows:
        if r.top_app:
            apps_by_rule[r.rule_id][r.top_app] += r.alert_count
        if r.device_name:
            devices_by_rule[r.rule_id][r.device_name] += r.alert_count
        max_obs_by_rule[r.rule_id] = max(max_obs_by_rule[r.rule_id], r.max_observed_value)

    rule_map = {summary.rule_id: summary for summary in alert_trends.by_rule}
    recs: list[MitigationRecommendation] = []

    # 1. Doomscrolling Streak playbook
    doom = rule_map.get(AlertRuleId.DOOMSCROLLING_STREAK.value)
    if doom and doom.count > 0:
        apps = [a for a, _ in apps_by_rule[doom.rule_id].most_common(3)]
        app_str = ", ".join(apps) if apps else "Social/Entertainment apps"
        peak_win = _format_hour_window(doom.peak_hour_local)
        peak_min = max_obs_by_rule[doom.rule_id] / 60.0
        prio = (
            MitigationPriority.HIGH
            if doom.critical_count > 0 or doom.count >= 3
            else MitigationPriority.MEDIUM
        )
        recs.append(
            MitigationRecommendation(
                id="mitigate-doomscrolling",
                priority=prio,
                domain=AlertDomain.ATTENTION,
                rule_id=doom.rule_id,
                title=f"Break {app_str} doomscrolling loops",
                evidence=(
                    f"{doom.count} doomscrolling alert(s) ({doom.critical_count} critical), "
                    f"peaking at {peak_min:.0f}m in a 30m window"
                    + (f" around {peak_win}" if peak_win else "")
                    + (f" on {doom.top_device}" if doom.top_device else "")
                    + "."
                ),
                next_steps=[
                    f"Set a 20m daily App Limit / site timer on {app_str}.",
                    (
                        f"Schedule a Focus Filter or Grayscale automation 15m before {peak_win}."
                        if peak_win
                        else "Enable Grayscale or remove social apps from the first Home Screen."
                    ),
                    (
                        "Replace passive feeds with a 5-minute physical reset "
                        "when the 20m warning hits."
                    ),
                ],
                target_metric=(
                    "Reduce doomscrolling streaks by >= 50% next week (0 critical streaks)."
                ),
                affected_apps=apps,
                peak_window_local=peak_win,
            )
        )

    # 2. Late-Night Guard playbook
    late = rule_map.get(AlertRuleId.LATE_NIGHT_GUARD.value)
    if late and late.count > 0:
        apps = [a for a, _ in apps_by_rule[late.rule_id].most_common(3)]
        app_str = ", ".join(apps) if apps else "evening social/video apps"
        peak_win = _format_hour_window(late.peak_hour_local)
        prio = (
            MitigationPriority.HIGH
            if late.count >= 3 or late.critical_count > 0
            else MitigationPriority.MEDIUM
        )
        recs.append(
            MitigationRecommendation(
                id="mitigate-late-night",
                priority=prio,
                domain=AlertDomain.RECOVERY,
                rule_id=late.rule_id,
                title="Protect sleep window after 23:00 (UTC+8)",
                evidence=(
                    f"{late.count} late-night alert(s) during quiet hours"
                    + (f" (most frequent at {peak_win})" if peak_win else "")
                    + f", led by {app_str}"
                    + (f" on {late.top_device}" if late.top_device else "")
                    + "."
                ),
                next_steps=[
                    "Enable iOS Sleep Focus + Screen Time Downtime starting at 23:00 (UTC+8).",
                    f"Exclude {app_str} from 'Always Allowed' apps during Downtime.",
                    (
                        "Charge your phone outside arm's reach of bed and switch "
                        "to a book or audio after 23:00."
                    ),
                ],
                target_metric="Keep late-night alerts <= 1 per week.",
                affected_apps=apps,
                peak_window_local=peak_win,
            )
        )

    # 3. Distraction / Context-Switch Burst playbook
    burst = rule_map.get(AlertRuleId.PING_BURST.value)
    if burst and burst.count > 0:
        apps = [a for a, _ in apps_by_rule[burst.rule_id].most_common(3)]
        app_str = ", ".join(apps) if apps else "chat & social tabs"
        peak_win = _format_hour_window(burst.peak_hour_local)
        prio = (
            MitigationPriority.HIGH
            if burst.critical_count > 0 or burst.count >= 5
            else MitigationPriority.MEDIUM
        )
        recs.append(
            MitigationRecommendation(
                id="mitigate-ping-burst",
                priority=prio,
                domain=AlertDomain.FOCUS_HYGIENE,
                rule_id=burst.rule_id,
                title="Batch notifications & cut rapid context switching",
                evidence=(
                    f"{burst.count} distraction/chat switch burst(s)"
                    + (f" peaking around {peak_win}" if peak_win else "")
                    + f" involving {app_str}."
                ),
                next_steps=[
                    (
                        "Turn on macOS Work Focus during 45–60m deep-work blocks "
                        "to silence badge pings."
                    ),
                    (
                        f"Close or pin {app_str} into scheduled check-in windows "
                        "(e.g. top of every hour)."
                    ),
                    "Keep a separate Chrome profile/window for work vs personal browsing.",
                ],
                target_metric="Cut context-switch bursts below 2 per day.",
                affected_apps=apps,
                peak_window_local=peak_win,
            )
        )

    # 4. Daily Distraction Budget playbook
    budget = rule_map.get(AlertRuleId.DAILY_DISTRACTION_BUDGET.value)
    if budget and budget.count > 0:
        apps = [a for a, _ in apps_by_rule[budget.rule_id].most_common(3)]
        peak_min = max_obs_by_rule[budget.rule_id] / 60.0
        recs.append(
            MitigationRecommendation(
                id="mitigate-daily-budget",
                priority=(
                    MitigationPriority.HIGH
                    if budget.critical_count > 0
                    else MitigationPriority.MEDIUM
                ),
                domain=AlertDomain.ATTENTION,
                rule_id=budget.rule_id,
                title="Reclaim daily cross-device distraction budget",
                evidence=(
                    f"Cross-device Social/Entertainment budget was exceeded {budget.count} time(s) "
                    f"(peak {peak_min:.0f}m combined in one day)."
                ),
                next_steps=[
                    (
                        "Pick a hard daily distraction budget "
                        "(e.g. 45–60m combined across Mac & iPhone)."
                    ),
                    "Review your top 2 distraction apps in the Overview tab each evening.",
                    "Front-load one 60m deep-work block before opening any social feed.",
                ],
                target_metric=(
                    "Stay under 60m/day combined Social + Entertainment on >= 5 days/week."
                ),
                affected_apps=apps,
                peak_window_local=_format_hour_window(budget.peak_hour_local),
            )
        )

    # 5. Marathon Screen Fatigue playbook
    marathon = rule_map.get(AlertRuleId.MARATHON_SCREEN_FATIGUE.value)
    if marathon and marathon.count > 0:
        apps = [a for a, _ in apps_by_rule[marathon.rule_id].most_common(3)]
        peak_min = max_obs_by_rule[marathon.rule_id] / 60.0
        recs.append(
            MitigationRecommendation(
                id="mitigate-marathon-fatigue",
                priority=(
                    MitigationPriority.HIGH
                    if marathon.critical_count > 0
                    else MitigationPriority.MEDIUM
                ),
                domain=AlertDomain.RECOVERY,
                rule_id=marathon.rule_id,
                title="Add micro-breaks to long continuous sessions",
                evidence=(
                    f"{marathon.count} continuous screen marathon(s) detected without a 5m break "
                    f"(longest streak {peak_min:.0f}m)."
                ),
                next_steps=[
                    "Take a 5-minute stand-up / hydration break every 75–90 minutes of deep work.",
                    "Apply the 20-20-20 eye rule (look 20 ft away for 20s every 20m).",
                    "Step away from screens during lunch so afternoon focus stays sharp.",
                ],
                target_metric="Zero > 150m uninterrupted screen marathons.",
                affected_apps=apps,
                peak_window_local=_format_hour_window(marathon.peak_hour_local),
            )
        )

    # 6. Positive reinforcement or baseline guidance
    if (
        (productive_share >= 50.0 and total_sec > 0)
        or (alert_trends.delta_pct is not None and alert_trends.delta_pct <= -15.0)
        or (alert_trends.total_alerts == 0 and active_days > 0)
    ):
        if alert_trends.delta_pct is not None and alert_trends.delta_pct <= -15.0:
            ev = (
                f"Alerts dropped {abs(alert_trends.delta_pct):.1f}% compared to the prior period "
                f"({alert_trends.prev_period_alerts} -> {alert_trends.total_alerts}), with "
                f"{productive_share:.1f}% productive share."
            )
        elif alert_trends.total_alerts == 0:
            ev = (
                f"Zero behavioral alerts triggered across {active_days} active day(s) "
                f"with {productive_share:.1f}% productive share."
            )
        else:
            ev = (
                f"Strong deep-work ratio: {productive_share:.1f}% of tracked screen time went to "
                f"Productivity & Reading (vs {distraction_share:.1f}% Social/Entertainment)."
            )
        recs.append(
            MitigationRecommendation(
                id="positive-momentum",
                priority=MitigationPriority.POSITIVE,
                domain=AlertDomain.FOCUS_HYGIENE,
                rule_id="focus_balance",
                title="Strong focus momentum — lock in your winning routine",
                evidence=ev,
                next_steps=[
                    "Protect your highest-output morning/afternoon blocks on your calendar.",
                    (
                        "Keep using the Overview tab to spot new 'Other' apps "
                        "and keep categories sharp."
                    ),
                ],
                target_metric="Maintain Focus Health Score >= 80.",
                affected_apps=[],
                peak_window_local=None,
            )
        )
    elif not recs:
        recs.append(
            MitigationRecommendation(
                id="baseline-collecting",
                priority=MitigationPriority.POSITIVE,
                domain=AlertDomain.FOCUS_HYGIENE,
                rule_id="focus_balance",
                title="Collecting baseline — keep your collectors running",
                evidence=(
                    "No behavioral alerts recorded in this date range yet. As Mac, Chrome, and "
                    "iPhone sessions stream in, FocusShield will surface tailored mitigation steps."
                ),
                next_steps=[
                    (
                        "Verify your macOS collector and Chrome extension stay "
                        "connected during workdays."
                    ),
                    "Run or schedule daily Airflow rollups to preserve long-term alert trends.",
                ],
                target_metric="Build 7 days of multi-device baseline history.",
                affected_apps=[],
                peak_window_local=None,
            )
        )

    prio_rank = {
        MitigationPriority.HIGH: 0,
        MitigationPriority.MEDIUM: 1,
        MitigationPriority.POSITIVE: 2,
    }
    recs.sort(key=lambda item: prio_rank[item.priority])

    return FocusInsightsResponse(
        start_date=start_date,
        end_date=end_date,
        device_id=device_id,
        health=health,
        recommendations=recs[:5],
    )
