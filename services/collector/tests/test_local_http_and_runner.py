from __future__ import annotations

import json
import plistlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import CollectorConfig, TitleMode, load_config, write_config
from focus_shield_collector.launchd import (
    render_app_info_plist,
    render_launchd_plist,
    render_launcher_c_source,
)
from focus_shield_collector.local_http import LocalLoopbackServer
from focus_shield_collector.logging import configure_logging
from focus_shield_collector.privacy import PrivacyFilter
from focus_shield_collector.runner import CollectorRunner
from focus_shield_collector.sensors import StaticWindowSensor, WindowSample
from focus_shield_collector.spool import SpooledEvent, SQLiteSpool
from focus_shield_collector.transport import DeliveryResult


class _RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list[SpooledEvent]] = []

    def deliver(self, events: list[SpooledEvent]) -> DeliveryResult:
        self.batches.append(list(events))
        return DeliveryResult(transport="fake", delivered_count=len(events), details={})


def test_config_roundtrip_and_launchd_plist(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    original = CollectorConfig(
        device_id="macos-robin",
        device_name="Robin MacBook Pro",
        s3_bucket="focus-shield-raw-logs-473457505404",
        local_token="super-secret-loopback-token-1234",
        app_category_overrides={"MyIDE": "Productivity"},
    )
    write_config(original, cfg_path)
    assert (cfg_path.stat().st_mode & 0o777) == 0o600

    loaded = load_config(cfg_path)
    assert loaded.device_id == "macos-robin"
    assert loaded.s3_bucket == "focus-shield-raw-logs-473457505404"
    assert loaded.local_token == "super-secret-loopback-token-1234"
    assert loaded.app_category_overrides == {"MyIDE": "Productivity"}

    plist_bytes = render_launchd_plist(
        executable_path="/usr/local/bin/focus-shield-collector",
        config_path=cfg_path,
    )
    parsed = plistlib.loads(plist_bytes)
    assert parsed["Label"] == "com.focusshield.collector"
    assert parsed["RunAtLoad"] is True
    assert parsed["ProgramArguments"] == [
        "/usr/local/bin/focus-shield-collector",
        "run",
        "--config",
        str(cfg_path),
    ]

    app_info = plistlib.loads(render_app_info_plist())
    assert app_info["CFBundleIdentifier"] == "com.focusshield.collector"
    assert app_info["LSUIElement"] is True

    c_src = render_launcher_c_source(
        collector_bin="/opt/venv/bin/focus-shield-collector",
        config_path=cfg_path,
    )
    assert "execv(collector_bin, argv);" in c_src
    assert "/opt/venv/bin/focus-shield-collector" in c_src

    app_plist = plistlib.loads(
        render_launchd_plist(
            executable_path="/Applications/FocusShieldCollector.app/Contents/MacOS/FocusShieldCollector",
            config_path=cfg_path,
            program_arguments=[
                "/Applications/FocusShieldCollector.app/Contents/MacOS/FocusShieldCollector"
            ],
            associated_bundle_id="com.focusshield.collector",
        )
    )
    assert app_plist["AssociatedBundleIdentifiers"] == ["com.focusshield.collector"]


def test_loopback_server_enforces_host_auth_and_privacy(tmp_path: Path) -> None:
    spool = SQLiteSpool(tmp_path / "spool.db")
    privacy = PrivacyFilter(
        denylist_apps=["1Password"],
        denylist_domains=["accounts.google.com"],
        title_mode=TitleMode.HASH,
    )
    categorizer = ActivityCategorizer()

    with pytest.raises(ValueError, match="loopback"):
        LocalLoopbackServer(
            host="0.0.0.0",
            port=0,
            local_token="tok-1234567890abcdef",
            device_id="macos-test",
            device_name="Test Mac",
            spool=spool,
            privacy=privacy,
            categorizer=categorizer,
        )

    browser_pings = 0

    def _on_browser() -> None:
        nonlocal browser_pings
        browser_pings += 1

    server = LocalLoopbackServer(
        host="127.0.0.1",
        port=0,
        local_token="tok-1234567890abcdef",
        device_id="macos-test",
        device_name="Test Mac",
        spool=spool,
        privacy=privacy,
        categorizer=categorizer,
        on_browser_activity=_on_browser,
    )
    try:
        status_code, health_body = server.dispatch_request(method="GET", path="/health")
        assert status_code == 200
        assert health_body["status"] == "ok"
        assert health_body["auth_valid"] is False

        auth_health_code, auth_health_body = server.dispatch_request(
            method="GET",
            path="/health",
            authorization="Bearer tok-1234567890abcdef",
        )
        assert auth_health_code == 200
        assert auth_health_body["auth_valid"] is True

        # Unauthorized request blocked with 401.
        unauth_code, _ = server.dispatch_request(
            method="POST",
            path="/v1/browser-events",
            raw_body=b'{"events":[]}',
        )
        assert unauth_code == 401

        # Authorized batch drops incognito + denied domain + internal URL, accepts youtube.com.
        t0 = datetime(2026, 12, 18, 14, 0, 0, tzinfo=UTC)
        payload = {
            "events": [
                {
                    "url": "https://www.youtube.com/watch?v=secret",
                    "title": "Private Video Title",
                    "started_at": t0.isoformat(),
                    "ended_at": (t0 + timedelta(seconds=60)).isoformat(),
                    "incognito": False,
                },
                {
                    "url": "https://reddit.com/r/secret",
                    "started_at": t0.isoformat(),
                    "ended_at": (t0 + timedelta(seconds=60)).isoformat(),
                    "incognito": True,
                },
                {
                    "url": "https://accounts.google.com/signin",
                    "started_at": t0.isoformat(),
                    "ended_at": (t0 + timedelta(seconds=60)).isoformat(),
                    "incognito": False,
                },
                {
                    "url": "chrome://settings",
                    "started_at": t0.isoformat(),
                    "ended_at": (t0 + timedelta(seconds=60)).isoformat(),
                    "incognito": False,
                },
            ]
        }
        post_code, post_body = server.dispatch_request(
            method="POST",
            path="/v1/browser-events",
            authorization="Bearer tok-1234567890abcdef",
            raw_body=json.dumps(payload).encode("utf-8"),
        )
        assert post_code == 202
        assert post_body == {"accepted": 1, "dropped": 3}
        assert browser_pings == 1

        spooled = spool.fetch_pending(limit=10)
        assert len(spooled) == 1
        assert '"app_name":"youtube.com"' in spooled[0].payload_json
        assert "watch?v=secret" not in spooled[0].payload_json
        assert "sha256:" in spooled[0].payload_json
    finally:
        spool.close()


def test_collector_runner_polls_and_flushes(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 18, 15, 0, 0, tzinfo=UTC)
    sensor = StaticWindowSensor(
        [
            WindowSample("Visual Studio Code", "com.microsoft.VSCode", "main.py", 0, t0),
            WindowSample(
                "Visual Studio Code",
                "com.microsoft.VSCode",
                "main.py",
                1,
                t0 + timedelta(seconds=30),
            ),
            WindowSample(
                "Slack",
                "com.tinyspeck.slackmacgap",
                "dev",
                0,
                t0 + timedelta(seconds=45),
            ),
        ]
    )
    cfg = CollectorConfig(
        device_id="macos-runner-test",
        spool_path=str(tmp_path / "spool.db"),
        poll_interval_sec=1.0,
        flush_interval_sec=1.0,
    )
    transport = _RecordingTransport()
    runner = CollectorRunner(
        config=cfg,
        logger=configure_logging(),
        sensor=sensor,
        transport=transport,
        enable_loopback=False,
    )
    runner.run_forever(max_iterations=3)
    assert len(transport.batches) >= 1
    total_delivered = sum(len(b) for b in transport.batches)
    assert total_delivered == 1
