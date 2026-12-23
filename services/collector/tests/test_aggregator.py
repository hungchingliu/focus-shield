from __future__ import annotations

from datetime import UTC, datetime, timedelta

from focus_shield.contracts import ActivityCategory
from focus_shield_collector.aggregator import SOURCE_MACOS_WINDOW, SessionAggregator
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import TitleMode
from focus_shield_collector.privacy import PrivacyFilter
from focus_shield_collector.sensors import WindowSample


def _build_aggregator(
    *,
    dedupe_browser_apps: bool = True,
    max_chunk_sec: int = 300,
) -> SessionAggregator:
    return SessionAggregator(
        device_id="macos-test",
        device_name="Test Mac",
        privacy=PrivacyFilter(
            denylist_apps=["1Password"],
            denylist_domains=[],
            title_mode=TitleMode.HASH,
        ),
        categorizer=ActivityCategorizer(),
        idle_threshold_sec=120,
        min_session_sec=3,
        max_chunk_sec=max_chunk_sec,
        dedupe_browser_apps=dedupe_browser_apps,
        browser_ext_active_ttl_sec=90,
        browser_app_names=["Google Chrome"],
    )


def test_coalesces_app_intervals_and_drops_micro_glitches() -> None:
    agg = _build_aggregator()
    t0 = datetime(2026, 12, 18, 10, 0, 0, tzinfo=UTC)

    s0 = WindowSample("Visual Studio Code", "com.microsoft.VSCode", "app.py", 0, t0)
    s1 = WindowSample(
        "Visual Studio Code", "com.microsoft.VSCode", "app.py", 1, t0 + timedelta(seconds=10)
    )
    assert agg.observe(s0) == []
    assert agg.observe(s1) == []

    # Switching to Slack emits the closed VS Code interval (15s) with hashed title.
    s2 = WindowSample(
        "Slack", "com.tinyspeck.slackmacgap", "general", 0, t0 + timedelta(seconds=15)
    )
    emitted = agg.observe(s2)
    assert len(emitted) == 1
    ev = emitted[0]
    assert ev.source == SOURCE_MACOS_WINDOW
    assert ev.app_name == "Visual Studio Code"
    assert ev.category == ActivityCategory.PRODUCTIVITY
    assert ev.duration_sec == 15
    assert ev.title.startswith("sha256:")

    # Quick 1-second micro-switch away from Slack is dropped (< min_session_sec=3).
    s3 = WindowSample("Finder", "com.apple.finder", "", 0, t0 + timedelta(seconds=16))
    assert agg.observe(s3) == []

    # Going idle closes Finder after 5s.
    idle_events = agg.observe(
        WindowSample("Finder", "com.apple.finder", "", 130, t0 + timedelta(seconds=21))
    )
    assert len(idle_events) == 1
    assert idle_events[0].app_name == "Finder"
    assert idle_events[0].duration_sec == 5


def test_browser_app_deduplication_prevents_double_counting_chrome() -> None:
    agg = _build_aggregator(dedupe_browser_apps=True)
    t0 = datetime(2026, 12, 18, 10, 0, 0, tzinfo=UTC)

    # Mark Chrome extension as active -> generic Google Chrome macOS samples are suppressed.
    agg.mark_browser_extension_active(t0)
    c1 = WindowSample("Google Chrome", "com.google.Chrome", "", 0, t0 + timedelta(seconds=5))
    c2 = WindowSample("Google Chrome", "com.google.Chrome", "", 0, t0 + timedelta(seconds=25))
    assert agg.observe(c1) == []
    assert agg.observe(c2) == []
    assert agg.flush(ended_at=t0 + timedelta(seconds=30)) == []

    # After TTL expires (> 90s), macOS collector automatically resumes tracking Chrome.
    t_after = t0 + timedelta(seconds=100)
    assert agg.observe(WindowSample("Google Chrome", "com.google.Chrome", "", 0, t_after)) == []
    resumed = agg.flush(ended_at=t_after + timedelta(seconds=20))
    assert len(resumed) == 1
    assert resumed[0].app_name == "Google Chrome"
    assert resumed[0].duration_sec == 20


def test_midnight_crossover_splits_deterministically() -> None:
    agg = _build_aggregator(max_chunk_sec=600)
    t0 = datetime(2026, 12, 18, 23, 58, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 19, 0, 2, 0, tzinfo=UTC)

    assert agg.observe(WindowSample("Visual Studio Code", "com.microsoft.VSCode", "", 0, t0)) == []
    events = agg.flush(ended_at=t1)
    assert len(events) == 2
    assert events[0].started_at.date().isoformat() == "2026-12-18"
    assert events[0].duration_sec == 120
    assert events[1].started_at.date().isoformat() == "2026-12-19"
    assert events[1].duration_sec == 120
    assert events[0].event_id != events[1].event_id

    # Re-running with identical timestamps yields identical UUIDv5 IDs.
    agg2 = _build_aggregator(max_chunk_sec=600)
    agg2.observe(WindowSample("Visual Studio Code", "com.microsoft.VSCode", "", 0, t0))
    events2 = agg2.flush(ended_at=t1)
    assert [e.event_id for e in events] == [e.event_id for e in events2]
