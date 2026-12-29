from __future__ import annotations

from unittest.mock import patch

from focus_shield_collector.sensors import MacOSWindowSensor, parse_lsappinfo_output


def test_parse_lsappinfo_output_extracts_name_bundle_and_pid() -> None:
    sample = (
        '"LSDisplayName"="Antigravity"\n'
        '"CFBundleIdentifier"="com.google.antigravity"\n'
        '"pid"=81789\n'
    )
    assert parse_lsappinfo_output(sample) == ("Antigravity", "com.google.antigravity", 81789)
    assert parse_lsappinfo_output("") == ("", "", None)


def test_macos_window_sensor_reflects_live_app_switches_without_runloop_caching() -> None:
    sensor = MacOSWindowSensor(capture_window_title=False)
    sensor._use_quartz = False

    sequence = [
        ("Google Chrome", "com.google.Chrome", 101),
        ("Antigravity", "com.google.antigravity", 202),
        ("Terminal", "com.apple.Terminal", 303),
    ]
    seq_iter = iter(sequence)

    with (
        patch("focus_shield_collector.sensors.sys.platform", "darwin"),
        patch.object(sensor, "_frontmost_app_lsappinfo", side_effect=lambda: next(seq_iter)),
        patch.object(sensor, "_idle_seconds_ioreg", return_value=1.5),
    ):
        s1 = sensor.sample()
        s2 = sensor.sample()
        s3 = sensor.sample()

    assert s1 is not None and s1.app_name == "Google Chrome"
    assert s2 is not None and s2.app_name == "Antigravity"
    assert s3 is not None and s3.app_name == "Terminal"
    assert s2.bundle_id == "com.google.antigravity"
    assert s2.idle_sec == 1.5
