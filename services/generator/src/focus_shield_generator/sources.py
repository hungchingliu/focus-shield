from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from focus_shield.contracts import ActivityCategory


@dataclass(frozen=True)
class AppTemplate:
    app_name: str
    category: ActivityCategory
    titles: tuple[str, ...]
    min_sec: int
    max_sec: int
    weight_normal: int
    weight_heavy_sns: int
    extra_metadata: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True)
class SourceSpec:
    source_id: str
    devices: tuple[tuple[str, str], ...]
    apps: tuple[AppTemplate, ...]
    emit_pings: bool = False


IOS_SCREENTIME_SPEC = SourceSpec(
    source_id="ios-screentime-mock",
    devices=(
        ("iphone-15-pro", "iPhone 15 Pro"),
        ("macbook-pro-14", "MacBook Pro 14"),
    ),
    apps=(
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
    ),
)

MACOS_WINDOW_SPEC = SourceSpec(
    source_id="macos-window-mock",
    devices=(("macbook-pro-14", "MacBook Pro 14"),),
    apps=(
        AppTemplate(
            app_name="VS Code",
            category=ActivityCategory.PRODUCTIVITY,
            titles=("services/api/app.py", "infra/local/docker-compose.yml", "pytest run"),
            min_sec=600,
            max_sec=3600,
            weight_normal=35,
            weight_heavy_sns=15,
            extra_metadata=(("bundle_id", "com.microsoft.VSCode"), ("display_id", "built-in")),
        ),
        AppTemplate(
            app_name="iTerm2",
            category=ActivityCategory.PRODUCTIVITY,
            titles=("docker compose logs", "clickhouse-client", "git status"),
            min_sec=180,
            max_sec=1500,
            weight_normal=25,
            weight_heavy_sns=10,
            extra_metadata=(("bundle_id", "com.googlecode.iterm2"), ("display_id", "external-4k")),
        ),
        AppTemplate(
            app_name="Figma",
            category=ActivityCategory.PRODUCTIVITY,
            titles=("Dashboard wireframes", "Architecture diagram"),
            min_sec=300,
            max_sec=2400,
            weight_normal=15,
            weight_heavy_sns=10,
            extra_metadata=(("bundle_id", "com.figma.Desktop"), ("display_id", "external-4k")),
        ),
        AppTemplate(
            app_name="Notion",
            category=ActivityCategory.READING,
            titles=("M3 Spec Notes", "System Design Prep", "Runbook draft"),
            min_sec=240,
            max_sec=1800,
            weight_normal=15,
            weight_heavy_sns=10,
            extra_metadata=(("bundle_id", "notion.id"), ("display_id", "built-in")),
        ),
        AppTemplate(
            app_name="Spotify",
            category=ActivityCategory.ENTERTAINMENT,
            titles=("Deep Focus playlist", "Lo-fi coding beats"),
            min_sec=120,
            max_sec=900,
            weight_normal=10,
            weight_heavy_sns=25,
            extra_metadata=(("bundle_id", "com.spotify.client"), ("display_id", "built-in")),
        ),
    ),
)

BROWSER_EXT_SPEC = SourceSpec(
    source_id="browser-ext-mock",
    devices=(("macbook-pro-14", "MacBook Pro 14"),),
    apps=(
        AppTemplate(
            app_name="Chrome - GitHub",
            category=ActivityCategory.PRODUCTIVITY,
            titles=("Pull Request #42 review", "FocusShield issues", "Actions workflow"),
            min_sec=180,
            max_sec=1800,
            weight_normal=30,
            weight_heavy_sns=10,
            extra_metadata=(("browser", "Chrome"), ("domain", "github.com")),
        ),
        AppTemplate(
            app_name="Chrome - Docs",
            category=ActivityCategory.READING,
            titles=("ClickHouse ReplacingMergeTree docs", "FastAPI OpenAPI guide", "PromQL docs"),
            min_sec=240,
            max_sec=2100,
            weight_normal=25,
            weight_heavy_sns=10,
            extra_metadata=(("browser", "Chrome"), ("domain", "clickhouse.com")),
        ),
        AppTemplate(
            app_name="Chrome - Reddit",
            category=ActivityCategory.SOCIAL,
            titles=("r/dataengineering", "r/ExperiencedDevs", "Home feed"),
            min_sec=120,
            max_sec=1500,
            weight_normal=15,
            weight_heavy_sns=40,
            extra_metadata=(("browser", "Chrome"), ("domain", "reddit.com")),
        ),
        AppTemplate(
            app_name="Chrome - YouTube",
            category=ActivityCategory.ENTERTAINMENT,
            titles=("Airflow Architecture Talk", "Kubernetes Networking", "Shorts"),
            min_sec=240,
            max_sec=2400,
            weight_normal=20,
            weight_heavy_sns=35,
            extra_metadata=(("browser", "Chrome"), ("domain", "youtube.com")),
        ),
        AppTemplate(
            app_name="Chrome - HackerNews",
            category=ActivityCategory.READING,
            titles=("Front page", "Show HN discussions"),
            min_sec=120,
            max_sec=900,
            weight_normal=10,
            weight_heavy_sns=15,
            extra_metadata=(("browser", "Chrome"), ("domain", "news.ycombinator.com")),
        ),
    ),
)

CHAT_PING_SPEC = SourceSpec(
    source_id="chat-ping-mock",
    devices=(
        ("iphone-15-pro", "iPhone 15 Pro"),
        ("macbook-pro-14", "MacBook Pro 14"),
    ),
    emit_pings=True,
    apps=(
        AppTemplate(
            app_name="Slack",
            category=ActivityCategory.COMMUNICATION,
            titles=("#eng-datahub ping", "#alerts-ops thread", "DM reply"),
            min_sec=30,
            max_sec=300,
            weight_normal=35,
            weight_heavy_sns=25,
            extra_metadata=(("channel_type", "workspace"),),
        ),
        AppTemplate(
            app_name="Discord",
            category=ActivityCategory.SOCIAL,
            titles=("Python community chat", "Gaming voice lobby", "Server announcements"),
            min_sec=60,
            max_sec=600,
            weight_normal=20,
            weight_heavy_sns=40,
            extra_metadata=(("channel_type", "community"),),
        ),
        AppTemplate(
            app_name="Messages",
            category=ActivityCategory.COMMUNICATION,
            titles=("Family group chat", "Weekend plans"),
            min_sec=30,
            max_sec=240,
            weight_normal=25,
            weight_heavy_sns=20,
            extra_metadata=(("channel_type", "direct"),),
        ),
        AppTemplate(
            app_name="WhatsApp",
            category=ActivityCategory.COMMUNICATION,
            titles=("Friend thread", "Quick voice note"),
            min_sec=30,
            max_sec=300,
            weight_normal=20,
            weight_heavy_sns=25,
            extra_metadata=(("channel_type", "direct"),),
        ),
    ),
)

CALENDAR_SPEC = SourceSpec(
    source_id="calendar-mock",
    devices=(("macbook-pro-14", "MacBook Pro 14"),),
    apps=(
        AppTemplate(
            app_name="Focus Block",
            category=ActivityCategory.PRODUCTIVITY,
            titles=("Deep Work: Backend ETL", "Deep Work: Architecture Design", "No-Meeting Block"),
            min_sec=1800,
            max_sec=5400,
            weight_normal=40,
            weight_heavy_sns=20,
            extra_metadata=(("event_type", "focus_block"), ("recurring", True)),
        ),
        AppTemplate(
            app_name="Google Meet",
            category=ActivityCategory.COMMUNICATION,
            titles=("Daily Standup", "DataHub Design Review", "1:1 Sync"),
            min_sec=900,
            max_sec=3600,
            weight_normal=35,
            weight_heavy_sns=35,
            extra_metadata=(("event_type", "meeting"), ("recurring", True)),
        ),
        AppTemplate(
            app_name="Google Calendar",
            category=ActivityCategory.UTILITIES,
            titles=("Sprint Planning", "Weekly Schedule Triage"),
            min_sec=300,
            max_sec=900,
            weight_normal=25,
            weight_heavy_sns=20,
            extra_metadata=(("event_type", "planning"), ("recurring", False)),
        ),
    ),
)

SOURCE_REGISTRY: dict[str, SourceSpec] = {
    IOS_SCREENTIME_SPEC.source_id: IOS_SCREENTIME_SPEC,
    MACOS_WINDOW_SPEC.source_id: MACOS_WINDOW_SPEC,
    BROWSER_EXT_SPEC.source_id: BROWSER_EXT_SPEC,
    CHAT_PING_SPEC.source_id: CHAT_PING_SPEC,
    CALENDAR_SPEC.source_id: CALENDAR_SPEC,
}

ALL_SOURCES: tuple[str, ...] = tuple(SOURCE_REGISTRY.keys())


def get_source_spec(source: str) -> SourceSpec:
    """Return the configured SourceSpec, falling back to iOS Screen Time template."""
    return SOURCE_REGISTRY.get(source, IOS_SCREENTIME_SPEC)


def build_source_metadata(
    spec: SourceSpec,
    tpl: AppTemplate,
    *,
    profile: str,
    seq: int,
    rng: random.Random,
) -> dict[str, Any]:
    meta: dict[str, Any] = {"profile": profile, "seq": seq}
    for key, val in tpl.extra_metadata:
        meta[key] = val

    if spec.source_id == "ios-screentime-mock":
        meta["pickups"] = rng.randint(1, 5)
    elif spec.source_id == "browser-ext-mock":
        meta["tab_switches"] = rng.randint(1, 14)
    elif spec.source_id == "chat-ping-mock":
        meta["mentions"] = rng.randint(0, 4)
    elif spec.source_id == "calendar-mock":
        meta["attendees"] = 1 if tpl.app_name == "Focus Block" else rng.randint(2, 8)
    return meta
