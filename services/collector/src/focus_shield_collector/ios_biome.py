from __future__ import annotations

import shutil
import struct
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from focus_shield.contracts import RawActivityEvent, split_event_at_utc_midnight
from focus_shield_collector.aggregator import (
    SOURCE_MACOS_WINDOW,
    build_deterministic_event_id,
)
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.ios_bundles import (
    DEFAULT_DENIED_IOS_BUNDLES,
    IosBundleResolver,
    humanize_bundle_id,
    resolve_ios_device_identity,
)
from focus_shield_collector.ios_knowledge import (
    SOURCE_IOS_SCREENTIME,
    cocoa_to_utc,
    utc_to_cocoa,
)
from focus_shield_collector.privacy import PrivacyFilter

DEFAULT_BIOME_INFOCUS_REMOTE_DIR = (
    Path.home() / "Library" / "Biome" / "streams" / "restricted" / "App.InFocus" / "remote"
)
DEFAULT_BIOME_INFOCUS_LOCAL_DIR = (
    Path.home() / "Library" / "Biome" / "streams" / "restricted" / "App.InFocus" / "local"
)

DEFAULT_MACOS_BUNDLES: dict[str, str] = {
    "com.google.antigravity": "Antigravity",
    "com.microsoft.vscode": "Visual Studio Code",
    "com.todesktop.230313mzl4w4u92": "Cursor",
    "com.exafunction.windsurf": "Windsurf",
    "dev.zed.zed": "Zed",
    "com.anthropic.claudefordesktop": "Claude",
    "com.openai.chat": "ChatGPT",
    "com.google.geminimacos": "Gemini",
    "com.google.gemini": "Gemini",
    "com.electron.dockerdesktop": "Docker Desktop",
    "com.google.chrome": "Google Chrome",
    "com.google.chrome.canary": "Google Chrome Canary",
    "org.chromium.chromium": "Chromium",
    "com.apple.safari": "Safari",
    "com.apple.terminal": "Terminal",
    "com.googlecode.iterm2": "iTerm2",
    "dev.warp.warp-stable": "Warp",
    "com.mitchellh.ghostty": "Ghostty",
    "com.apple.finder": "Finder",
    "com.apple.mail": "Mail",
    "com.apple.notes": "Notes",
    "com.apple.ical": "Calendar",
    "com.apple.preview": "Preview",
    "com.apple.systempreferences": "System Settings",
    "com.apple.activitymonitor": "Activity Monitor",
    "com.apple.dt.xcode": "Xcode",
    "com.docker.docker": "Docker Desktop",
    "com.tinyspeck.slackmacgap": "Slack",
    "com.hnc.discord": "Discord",
    "us.zoom.xos": "zoom.us",
    "jp.naver.line.mac": "LINE",
    "com.apple.mobilesms": "Messages",
    "com.spotify.client": "Spotify",
    "com.apple.music": "Music",
    "notion.id": "Notion",
    "md.obsidian": "Obsidian",
    "com.figma.desktop": "Figma",
}
IOS_BIOME_WATERMARK_STATE_KEY = "ios_biome_last_cocoa_ts"
SEGB_MAGIC = b"SEGB"
SEGB_V2_HEADER_SIZE = 32
SEGB_V2_TRAILER_SIZE = 16
SEGB_V2_RECORD_PREFIX_SIZE = 8
SEGB_STATE_WRITTEN = 1
MAX_BIOME_SESSION_GAP_SEC = 7200  # Cap unmatched open session duration at 2h


@dataclass(frozen=True)
class BiomeInFocusRecord:
    """Single decoded Apple Biome App.InFocus foreground transition event."""

    bundle_id: str
    starting: bool
    cocoa_ts: float


@dataclass(frozen=True)
class DiscoveredBiomeDevice:
    """Summary of one synced remote iOS Biome device directory."""

    raw_device_id: str
    device_id: str
    device_name: str
    segment_files: int
    records_decoded: int
    intervals_reconstructed: int
    earliest_utc: str
    latest_utc: str


@dataclass(frozen=True)
class BiomeDiagnostics:
    """Diagnostic report for Apple Biome App.InFocus/remote."""

    biome_dir: str
    exists: bool
    readable: bool
    error: str
    remote_devices: list[DiscoveredBiomeDevice]
    sample_top_apps: list[dict[str, Any]]


@dataclass(frozen=True)
class BiomeSyncResult:
    """Result of syncing synced remote iOS Biome App.InFocus segments."""

    events: list[RawActivityEvent]
    max_cocoa_ts: float
    records_decoded: int
    rows_dropped: int
    devices_seen: list[str]


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    end = len(buf)
    while pos < end:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return result, pos
        shift += 7
        if shift > 70:
            break
    raise ValueError("Truncated protobuf varint")


def decode_app_infocus_protobuf(
    payload: bytes,
    *,
    fallback_cocoa_ts: float,
) -> BiomeInFocusRecord | None:
    """Decode Apple Biome App.InFocus protobuf payload (zero third-party protobuf deps).

    Observed macOS 15+ wire layout:
    - field 3 (varint): starting (1 = entered foreground, 0/absent = exited foreground)
    - field 4 (fixed64 double): absoluteTimestamp (Cocoa epoch seconds)
    - field 6 (length-delimited UTF-8): bundleID
    """
    pos = 0
    end = len(payload)
    starting = False
    cocoa_ts = fallback_cocoa_ts
    bundle_id = ""

    while pos < end:
        tag_byte = payload[pos]
        if tag_byte == 0:
            # 4-byte alignment trailing zero padding
            break
        try:
            tag, pos = _read_varint(payload, pos)
        except ValueError:
            break
        field_num = tag >> 3
        wire_type = tag & 0x07

        if wire_type == 0:  # varint
            try:
                val, pos = _read_varint(payload, pos)
            except ValueError:
                break
            if field_num == 3:
                starting = bool(val)
        elif wire_type == 1:  # 64-bit (float64)
            if pos + 8 > end:
                break
            if field_num == 4:
                (ts_val,) = struct.unpack_from("<d", payload, pos)
                if ts_val > 0:
                    cocoa_ts = ts_val
            pos += 8
        elif wire_type == 2:  # length-delimited
            try:
                length, pos = _read_varint(payload, pos)
            except ValueError:
                break
            if pos + length > end:
                break
            raw_bytes = payload[pos : pos + length]
            pos += length
            if field_num == 6:
                bundle_id = raw_bytes.decode("utf-8", errors="ignore").strip()
        elif wire_type == 5:  # 32-bit
            if pos + 4 > end:
                break
            pos += 4
        else:
            break

    if not bundle_id:
        return None
    return BiomeInFocusRecord(bundle_id=bundle_id, starting=starting, cocoa_ts=cocoa_ts)


def parse_segb_v2_bytes(data: bytes) -> list[BiomeInFocusRecord]:
    """Parse an Apple Biome SEGB v2 segment file into decoded App.InFocus records."""
    total_len = len(data)
    if total_len < SEGB_V2_HEADER_SIZE + SEGB_V2_TRAILER_SIZE:
        return []
    if data[:4] != SEGB_MAGIC:
        return []

    (entry_count,) = struct.unpack_from("<I", data, 4)
    if entry_count == 0:
        return []
    trailer_total = entry_count * SEGB_V2_TRAILER_SIZE
    if SEGB_V2_HEADER_SIZE + trailer_total > total_len:
        return []

    records: list[BiomeInFocusRecord] = []
    prev_end_offset = 0

    for idx in range(entry_count):
        trailer_pos = total_len - (idx + 1) * SEGB_V2_TRAILER_SIZE
        end_offset, state, trailer_ts = struct.unpack_from("<IId", data, trailer_pos)
        if end_offset < prev_end_offset:
            break
        rec_start = SEGB_V2_HEADER_SIZE + prev_end_offset
        rec_end = SEGB_V2_HEADER_SIZE + end_offset
        prev_end_offset = end_offset

        if state != SEGB_STATE_WRITTEN:
            continue
        if rec_end > total_len - trailer_total:
            continue
        if rec_end - rec_start <= SEGB_V2_RECORD_PREFIX_SIZE:
            continue

        proto_payload = data[rec_start + SEGB_V2_RECORD_PREFIX_SIZE : rec_end]
        decoded = decode_app_infocus_protobuf(proto_payload, fallback_cocoa_ts=trailer_ts)
        if decoded is not None:
            records.append(decoded)

    return records


def _reconstruct_intervals(
    records: list[BiomeInFocusRecord],
    *,
    min_session_sec: int = 3,
    max_gap_sec: int = MAX_BIOME_SESSION_GAP_SEC,
) -> list[tuple[str, datetime, datetime, float]]:
    """Pair starting=True -> starting=False transitions into (bundle_id, start, end, end_cocoa)."""
    ordered = sorted(records, key=lambda r: r.cocoa_ts)
    intervals: list[tuple[str, datetime, datetime, float]] = []

    open_bundle: str | None = None
    open_cocoa_ts: float = 0.0

    for rec in ordered:
        if rec.starting:
            if open_bundle is not None and rec.cocoa_ts > open_cocoa_ts:
                dur = rec.cocoa_ts - open_cocoa_ts
                if min_session_sec <= dur <= max_gap_sec:
                    intervals.append(
                        (
                            open_bundle,
                            cocoa_to_utc(open_cocoa_ts),
                            cocoa_to_utc(rec.cocoa_ts),
                            rec.cocoa_ts,
                        )
                    )
            open_bundle = rec.bundle_id
            open_cocoa_ts = rec.cocoa_ts
        else:
            if open_bundle is not None and (
                rec.bundle_id == open_bundle or not rec.bundle_id
            ):
                dur = rec.cocoa_ts - open_cocoa_ts
                if min_session_sec <= dur <= max_gap_sec:
                    intervals.append(
                        (
                            open_bundle,
                            cocoa_to_utc(open_cocoa_ts),
                            cocoa_to_utc(rec.cocoa_ts),
                            rec.cocoa_ts,
                        )
                    )
                open_bundle = None
                open_cocoa_ts = 0.0

    return intervals


def _list_segment_files(device_dir: Path) -> list[Path]:
    return sorted(
        p
        for p in device_dir.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.name.isdigit()
    )


def _read_device_records_snapshot(device_dir: Path) -> tuple[int, list[BiomeInFocusRecord]]:
    seg_files = _list_segment_files(device_dir)
    if not seg_files:
        return (0, [])

    all_records: list[BiomeInFocusRecord] = []
    with tempfile.TemporaryDirectory(prefix="focus-shield-biome-") as tmpdir:
        tmp_root = Path(tmpdir)
        for seg in seg_files:
            copied = tmp_root / seg.name
            shutil.copy2(seg, copied)
            all_records.extend(parse_segb_v2_bytes(copied.read_bytes()))
    return (len(seg_files), all_records)


def inspect_biome_remote_dir(
    *,
    biome_dir: Path = DEFAULT_BIOME_INFOCUS_REMOTE_DIR,
    categorizer: ActivityCategorizer | None = None,
    device_name_overrides: dict[str, str] | None = None,
    bundle_overrides: dict[str, dict[str, str]] | None = None,
    fallback_ios_model: str = "",
) -> BiomeDiagnostics:
    """Inspect macOS Biome App.InFocus/remote for synced iPhone segments."""
    if not biome_dir.exists():
        return BiomeDiagnostics(
            biome_dir=str(biome_dir),
            exists=False,
            readable=False,
            error=f"Biome remote directory not found at {biome_dir}.",
            remote_devices=[],
            sample_top_apps=[],
        )

    resolver = IosBundleResolver(
        categorizer=categorizer or ActivityCategorizer(),
        bundle_overrides=bundle_overrides,
    )
    devices: list[DiscoveredBiomeDevice] = []
    app_durations: Counter[str] = Counter()
    app_sessions: Counter[str] = Counter()

    try:
        device_dirs = sorted(p for p in biome_dir.iterdir() if p.is_dir())
        for dev_dir in device_dirs:
            raw_id = dev_dir.name
            seg_count, records = _read_device_records_snapshot(dev_dir)
            if seg_count == 0:
                continue
            intervals = _reconstruct_intervals(records)
            model = fallback_ios_model if len(device_dirs) == 1 else ""
            dev_id, dev_name = resolve_ios_device_identity(
                raw_id,
                model=model,
                name_overrides=device_name_overrides,
            )
            earliest = (
                min(iv[1] for iv in intervals).isoformat() if intervals else ""
            )
            latest = (
                max(iv[2] for iv in intervals).isoformat() if intervals else ""
            )
            devices.append(
                DiscoveredBiomeDevice(
                    raw_device_id=raw_id,
                    device_id=dev_id,
                    device_name=dev_name,
                    segment_files=seg_count,
                    records_decoded=len(records),
                    intervals_reconstructed=len(intervals),
                    earliest_utc=earliest,
                    latest_utc=latest,
                )
            )
            for bundle_id, start_dt, end_dt, _end_cocoa in intervals:
                if bundle_id.lower() in DEFAULT_DENIED_IOS_BUNDLES:
                    continue
                dur_sec = round((end_dt - start_dt).total_seconds())
                app_durations[bundle_id] += dur_sec
                app_sessions[bundle_id] += 1
    except (PermissionError, OSError) as exc:
        return BiomeDiagnostics(
            biome_dir=str(biome_dir),
            exists=True,
            readable=False,
            error=str(exc),
            remote_devices=[],
            sample_top_apps=[],
        )

    top_apps: list[dict[str, Any]] = []
    for bundle_id, total_sec in app_durations.most_common(10):
        app_name, category = resolver.resolve(bundle_id)
        top_apps.append(
            {
                "bundle_id": bundle_id,
                "app_name": app_name,
                "category": category.value,
                "sessions": app_sessions[bundle_id],
                "total_sec": total_sec,
            }
        )

    return BiomeDiagnostics(
        biome_dir=str(biome_dir),
        exists=True,
        readable=True,
        error="",
        remote_devices=devices,
        sample_top_apps=top_apps,
    )


def read_ios_biome_events(
    *,
    biome_dir: Path = DEFAULT_BIOME_INFOCUS_REMOTE_DIR,
    privacy: PrivacyFilter,
    categorizer: ActivityCategorizer,
    since_cocoa_ts: float = 0.0,
    since_days: int | None = None,
    min_session_sec: int = 3,
    device_name_overrides: dict[str, str] | None = None,
    bundle_overrides: dict[str, dict[str, str]] | None = None,
    fallback_ios_model: str = "",
    now_utc: datetime | None = None,
) -> BiomeSyncResult:
    """Read synced iPhone App.InFocus Biome SEGB v2 segments into canonical RawActivityEvents."""
    if not biome_dir.exists():
        raise FileNotFoundError(f"Biome remote directory not found at {biome_dir}")

    resolver = IosBundleResolver(
        categorizer=categorizer,
        bundle_overrides=bundle_overrides,
    )

    min_cocoa_cutoff = since_cocoa_ts
    if since_days is not None and since_days > 0:
        anchor = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
        days_cutoff = utc_to_cocoa(anchor - timedelta(days=since_days))
        min_cocoa_cutoff = max(min_cocoa_cutoff, days_cutoff)

    events: list[RawActivityEvent] = []
    max_cocoa_ts = since_cocoa_ts
    total_records = 0
    rows_dropped = 0
    devices_seen: set[str] = set()

    device_dirs = sorted(p for p in biome_dir.iterdir() if p.is_dir())
    for dev_dir in device_dirs:
        raw_id = dev_dir.name
        seg_count, records = _read_device_records_snapshot(dev_dir)
        if seg_count == 0:
            continue
        total_records += len(records)

        model = fallback_ios_model if len(device_dirs) == 1 else ""
        device_id, device_name = resolve_ios_device_identity(
            raw_id,
            model=model,
            name_overrides=device_name_overrides,
        )

        intervals = _reconstruct_intervals(records, min_session_sec=min_session_sec)
        for bundle_id, start_utc, end_utc, end_cocoa in intervals:
            if end_cocoa <= min_cocoa_cutoff:
                continue
            if end_cocoa > max_cocoa_ts:
                max_cocoa_ts = end_cocoa

            if not bundle_id or bundle_id.lower() in DEFAULT_DENIED_IOS_BUNDLES:
                rows_dropped += 1
                continue

            app_name, category = resolver.resolve(bundle_id)
            if privacy.is_app_denied(app_name) or privacy.is_app_denied(bundle_id):
                rows_dropped += 1
                continue

            duration_sec = round((end_utc - start_utc).total_seconds())
            if duration_sec < min_session_sec or duration_sec > 86400:
                rows_dropped += 1
                continue

            event = RawActivityEvent(
                event_id=build_deterministic_event_id(
                    device_id=device_id,
                    source=SOURCE_IOS_SCREENTIME,
                    app_name=app_name,
                    started_at=start_utc,
                    ended_at=end_utc,
                ),
                source=SOURCE_IOS_SCREENTIME,
                device_id=device_id,
                device_name=device_name,
                app_name=app_name,
                title="",
                category=category,
                started_at=start_utc,
                ended_at=end_utc,
                duration_sec=duration_sec,
                metadata={
                    "collector": "ios-biome-segb2",
                    "stream": "App.InFocus/remote",
                    "bundle_id": bundle_id,
                },
            )
            events.extend(split_event_at_utc_midnight(event))
            devices_seen.add(device_id)

    return BiomeSyncResult(
        events=events,
        max_cocoa_ts=max_cocoa_ts,
        records_decoded=total_records,
        rows_dropped=rows_dropped,
        devices_seen=sorted(devices_seen),
    )


def resolve_macos_bundle_name(bundle_id: str) -> str:
    """Resolve a macOS CFBundleIdentifier to its canonical desktop display name."""
    norm = bundle_id.strip().lower()
    if norm in DEFAULT_MACOS_BUNDLES:
        return DEFAULT_MACOS_BUNDLES[norm]
    return humanize_bundle_id(bundle_id)


def read_local_mac_biome_events(
    *,
    start_date: date,
    end_date: date,
    device_id: str,
    device_name: str,
    privacy: PrivacyFilter,
    categorizer: ActivityCategorizer,
    exclude_apps: set[str] | None = None,
    biome_local_dir: Path = DEFAULT_BIOME_INFOCUS_LOCAL_DIR,
    min_session_sec: int = 3,
) -> dict[str, Any]:
    """Backfill local macOS foreground app intervals from Apple Biome App.InFocus/local."""
    if not biome_local_dir.exists():
        raise FileNotFoundError(f"Biome local directory not found at {biome_local_dir}")

    # macOS stores local segments directly under App.InFocus/local/ (or nested subdirs).
    seg_count, records = _read_device_records_snapshot(biome_local_dir)
    if seg_count == 0:
        for child in sorted(p for p in biome_local_dir.iterdir() if p.is_dir()):
            c_segs, c_recs = _read_device_records_snapshot(child)
            seg_count += c_segs
            records.extend(c_recs)

    intervals = _reconstruct_intervals(records, min_session_sec=min_session_sec)
    excluded_norm = {a.strip().lower() for a in (exclude_apps or set())}

    events: list[RawActivityEvent] = []
    rows_dropped = 0
    by_app: Counter[str] = Counter()
    by_date: Counter[str] = Counter()

    for bundle_id, start_utc, end_utc, _end_cocoa in intervals:
        if end_utc.date() < start_date or start_utc.date() > end_date:
            continue
        if not bundle_id or bundle_id.lower() in DEFAULT_DENIED_IOS_BUNDLES:
            rows_dropped += 1
            continue

        app_name = resolve_macos_bundle_name(bundle_id)
        if (
            app_name.lower() in excluded_norm
            or privacy.is_app_denied(app_name)
            or privacy.is_app_denied(bundle_id)
        ):
            rows_dropped += 1
            continue

        duration_sec = round((end_utc - start_utc).total_seconds())
        if duration_sec < min_session_sec or duration_sec > 86400:
            rows_dropped += 1
            continue

        category = categorizer.categorize_app(app_name)
        base_event = RawActivityEvent(
            event_id=build_deterministic_event_id(
                device_id=device_id,
                source=SOURCE_MACOS_WINDOW,
                app_name=app_name,
                started_at=start_utc,
                ended_at=end_utc,
            ),
            source=SOURCE_MACOS_WINDOW,
            device_id=device_id,
            device_name=device_name,
            app_name=app_name,
            title="",
            category=category,
            started_at=start_utc,
            ended_at=end_utc,
            duration_sec=duration_sec,
            metadata={
                "collector": "macos-biome-backfill",
                "stream": "App.InFocus/local",
                "bundle_id": bundle_id,
            },
        )
        for part in split_event_at_utc_midnight(base_event):
            ev_date = part.started_at.date()
            if start_date <= ev_date <= end_date:
                events.append(part)
                by_app[f"{part.app_name} ({part.category.value})"] += part.duration_sec
                by_date[ev_date.isoformat()] += part.duration_sec

    return {
        "events": events,
        "segment_files": seg_count,
        "records_decoded": len(records),
        "events_matched": len(events),
        "rows_dropped": rows_dropped,
        "by_date_sec": dict(sorted(by_date.items())),
        "top_apps_sec": dict(by_app.most_common(20)),
    }
