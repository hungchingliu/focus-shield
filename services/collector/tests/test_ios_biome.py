from __future__ import annotations

import struct
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from focus_shield.contracts import ActivityCategory
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import CollectorConfig, TitleMode
from focus_shield_collector.ios_biome import (
    SEGB_MAGIC,
    inspect_biome_remote_dir,
    parse_segb_v2_bytes,
    read_ios_biome_events,
    read_local_mac_biome_events,
)
from focus_shield_collector.ios_knowledge import SOURCE_IOS_SCREENTIME, utc_to_cocoa
from focus_shield_collector.logging import configure_logging
from focus_shield_collector.privacy import PrivacyFilter
from focus_shield_collector.runner import CollectorRunner
from focus_shield_collector.sensors import StaticWindowSensor
from focus_shield_collector.spool import SpooledEvent
from focus_shield_collector.transport import DeliveryResult


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            break
    return bytes(out)


def _encode_infocus_proto(*, bundle_id: str, starting: bool, cocoa_ts: float) -> bytes:
    buf = bytearray()
    # field 2 (type = 1)
    buf.extend(b"\x10\x01")
    # field 3 (starting bool)
    if starting:
        buf.extend(b"\x18\x01")
    # field 4 (absoluteTimestamp float64)
    buf.append((4 << 3) | 1)
    buf.extend(struct.pack("<d", cocoa_ts))
    # field 6 (bundleID string)
    raw_bundle = bundle_id.encode("utf-8")
    buf.append((6 << 3) | 2)
    buf.extend(_encode_varint(len(raw_bundle)))
    buf.extend(raw_bundle)
    return bytes(buf)


def _build_segb_v2_file(
    entries: list[tuple[str, bool, float, int]],
    *,
    creation_ts: float,
) -> bytes:
    """Build a valid Apple Biome SEGB v2 segment file matching macOS 15+ binary framing."""
    data_section = bytearray()
    trailers: list[bytes] = []

    for bundle_id, starting, cocoa_ts, state in entries:
        proto = _encode_infocus_proto(bundle_id=bundle_id, starting=starting, cocoa_ts=cocoa_ts)
        # 8-byte record prefix (crc32 + version) + protobuf + 4-byte alignment padding
        rec = bytearray(struct.pack("<II", 0xDEADBEEF, 10))
        rec.extend(proto)
        while len(rec) % 4 != 0:
            rec.append(0)
        data_section.extend(rec)
        trailers.append(struct.pack("<IId", len(data_section), state, cocoa_ts))

    header = struct.pack("<4sIdIIQ", SEGB_MAGIC, len(entries), creation_ts, 10, 0xFFFFFFFF, 0)
    # Trailer entries are stored backwards from EOF (entry 0 is the final 16 bytes).
    trailer_blob = b"".join(reversed(trailers))
    return header + bytes(data_section) + trailer_blob


class _FakeTransport:
    def deliver(self, events: list[SpooledEvent]) -> DeliveryResult:
        return DeliveryResult(transport="fake", delivered_count=len(events), details={})


def test_parse_segb_v2_and_read_ios_biome_events(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 22, 23, 55, 0, tzinfo=UTC)
    c0 = utc_to_cocoa(t0)

    raw_seg = _build_segb_v2_file(
        [
            # Threads 10m spanning UTC midnight (23:55 -> 00:05)
            ("com.burbn.barcelona", True, c0, 1),
            ("com.burbn.barcelona", False, c0 + 600, 1),
            # Tombstoned entry (state=3) -> ignored
            ("com.burbn.instagram", True, c0 + 700, 3),
            # 1Password -> dropped by sensitive bundle denylist
            ("com.agilebits.onepassword-ios", True, c0 + 800, 1),
            ("com.agilebits.onepassword-ios", False, c0 + 860, 1),
            # YouTube 5m session
            ("com.google.ios.youtube", True, c0 + 900, 1),
            ("com.google.ios.youtube", False, c0 + 1200, 1),
        ],
        creation_ts=c0,
    )

    decoded = parse_segb_v2_bytes(raw_seg)
    assert len(decoded) == 6
    assert decoded[0].bundle_id == "com.burbn.barcelona"
    assert decoded[0].starting is True

    remote_dir = tmp_path / "remote"
    dev_dir = remote_dir / "9B086325-81B3-44E5-BD6D-0E0E9A22CC41"
    dev_dir.mkdir(parents=True)
    (dev_dir / "819092423821152").write_bytes(raw_seg)

    diag = inspect_biome_remote_dir(biome_dir=remote_dir, fallback_ios_model="iPhone15,5")
    assert diag.exists is True
    assert diag.readable is True
    assert len(diag.remote_devices) == 1
    assert diag.remote_devices[0].device_name == "iPhone 15 Plus"
    assert diag.remote_devices[0].intervals_reconstructed == 3

    privacy = PrivacyFilter(
        denylist_apps=["1Password"],
        denylist_domains=[],
        title_mode=TitleMode.HASH,
    )
    res = read_ios_biome_events(
        biome_dir=remote_dir,
        privacy=privacy,
        categorizer=ActivityCategorizer(),
        fallback_ios_model="iPhone15,5",
    )
    # 2 midnight-split Threads segments + 1 YouTube segment = 3 canonical events
    assert len(res.events) == 3
    assert res.rows_dropped == 1  # 1Password dropped
    assert all(ev.source == SOURCE_IOS_SCREENTIME for ev in res.events)
    assert all(ev.device_name == "iPhone 15 Plus" for ev in res.events)

    threads_events = [ev for ev in res.events if ev.app_name == "Threads"]
    assert len(threads_events) == 2
    assert all(ev.category == ActivityCategory.SOCIAL for ev in threads_events)
    assert sorted(ev.started_at.date().isoformat() for ev in threads_events) == [
        "2026-12-22",
        "2026-12-23",
    ]


def test_runner_syncs_biome_with_incremental_watermark(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 23, 8, 0, 0, tzinfo=UTC)
    c0 = utc_to_cocoa(t0)

    remote_dir = tmp_path / "remote"
    dev_dir = remote_dir / "9B086325-81B3-44E5-BD6D-0E0E9A22CC41"
    dev_dir.mkdir(parents=True)
    seg_path = dev_dir / "819092423821152"
    seg_path.write_bytes(
        _build_segb_v2_file(
            [
                ("com.burbn.instagram", True, c0, 1),
                ("com.burbn.instagram", False, c0 + 180, 1),
            ],
            creation_ts=c0,
        )
    )

    cfg = CollectorConfig(
        device_id="macos-test",
        spool_path=str(tmp_path / "spool.db"),
        enable_ios_screentime=True,
        ios_knowledge_db_path=str(tmp_path / "nonexistent-knowledgeC.db"),
        ios_biome_remote_dir=str(remote_dir),
    )
    runner = CollectorRunner(
        config=cfg,
        logger=configure_logging(),
        sensor=StaticWindowSensor([]),
        transport=_FakeTransport(),
        enable_loopback=False,
    )
    try:
        first = runner.sync_ios_once()
        assert first["status"] == "ok"
        assert first["enqueued"] == 1
        assert first["watermark_biome_cocoa_ts"] > 0

        # Second sync scans same segment but watermark skips already-synced interval.
        second = runner.sync_ios_once()
        assert second["status"] == "ok"
        assert second["enqueued"] == 0

        # New segment with a later LINE session -> only the new session is enqueued.
        c1 = utc_to_cocoa(t0 + timedelta(minutes=10))
        (dev_dir / "819092423999999").write_bytes(
            _build_segb_v2_file(
                [
                    ("jp.naver.line", True, c1, 1),
                    ("jp.naver.line", False, c1 + 120, 1),
                ],
                creation_ts=c1,
            )
        )
        third = runner.sync_ios_once()
        assert third["status"] == "ok"
        assert third["enqueued"] == 1
    finally:
        runner._spool.close()


def test_read_local_mac_biome_events_backfills_non_browser_apps(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 28, 4, 0, 0, tzinfo=UTC)
    c0 = utc_to_cocoa(t0)

    local_dir = tmp_path / "local"
    local_dir.mkdir(parents=True)
    (local_dir / "819092423821152").write_bytes(
        _build_segb_v2_file(
            [
                ("com.google.antigravity", True, c0, 1),
                ("com.google.antigravity", False, c0 + 900, 1),
                ("com.google.Chrome", True, c0 + 910, 1),
                ("com.google.Chrome", False, c0 + 1500, 1),
                ("com.spotify.client", True, c0 + 1510, 1),
                ("com.spotify.client", False, c0 + 1810, 1),
            ],
            creation_ts=c0,
        )
    )

    privacy = PrivacyFilter(
        denylist_apps=["1Password"],
        denylist_domains=[],
        title_mode=TitleMode.HASH,
    )
    res = read_local_mac_biome_events(
        start_date=date(2026, 12, 28),
        end_date=date(2026, 12, 28),
        device_id="macos-test",
        device_name="MacBook (macOS)",
        privacy=privacy,
        categorizer=ActivityCategorizer(),
        exclude_apps={"Google Chrome"},
        biome_local_dir=local_dir,
    )
    events = res["events"]
    assert len(events) == 2
    assert {ev.app_name for ev in events} == {"Antigravity", "Spotify"}
    assert res["by_date_sec"] == {"2026-12-28": 1200}
    anti = next(ev for ev in events if ev.app_name == "Antigravity")
    assert anti.category == ActivityCategory.PRODUCTIVITY
    assert anti.source == "macos-window"
