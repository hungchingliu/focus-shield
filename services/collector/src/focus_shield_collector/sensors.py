from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

_HID_IDLE_RE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)')
_LS_DISPLAY_NAME_RE = re.compile(r'"LSDisplayName"\s*=\s*"([^"]*)"')
_LS_BUNDLE_ID_RE = re.compile(r'"CFBundleIdentifier"\s*=\s*"([^"]*)"')
_LS_PID_RE = re.compile(r'"pid"\s*=\s*(\d+)')


@dataclass(frozen=True)
class WindowSample:
    """Single point-in-time observation of the foreground desktop application."""

    app_name: str
    bundle_id: str
    window_title: str
    idle_sec: float
    observed_at: datetime


class WindowSensor(Protocol):
    """Cross-platform sensor interface for reading the active foreground application."""

    def sample(self) -> WindowSample | None: ...


def parse_lsappinfo_output(stdout: str) -> tuple[str, str, int | None]:
    """Parse ``lsappinfo info -only name -only bundleid -only pid`` output."""
    name_match = _LS_DISPLAY_NAME_RE.search(stdout)
    bundle_match = _LS_BUNDLE_ID_RE.search(stdout)
    pid_match = _LS_PID_RE.search(stdout)
    name = name_match.group(1).strip() if name_match else ""
    bundle = bundle_match.group(1).strip() if bundle_match else ""
    pid = int(pid_match.group(1)) if pid_match else None
    return (name, bundle, pid)


class MacOSWindowSensor:
    """Native macOS foreground window & hardware idle sensor.

    Queries macOS LaunchServices live via ``/usr/bin/lsappinfo`` so foreground app
    detection never goes stale in headless ``launchd`` Python daemons (where
    ``AppKit.NSWorkspace.frontmostApplication()`` caches without an active Cocoa
    ``NSRunLoop``). Uses ``Quartz.CGEventSourceSecondsSinceLastEventType`` when
    ``pyobjc`` is available (with ``/usr/sbin/ioreg`` fallback) for hardware HID idle
    time, requiring zero Accessibility or Screen Recording prompts.
    """

    def __init__(self, *, capture_window_title: bool = False) -> None:
        self._capture_window_title = capture_window_title
        self._use_quartz = self._detect_quartz()
        self._lsappinfo_bin = shutil.which("lsappinfo") or "/usr/bin/lsappinfo"
        self._ioreg_bin = shutil.which("ioreg") or "/usr/sbin/ioreg"

    @staticmethod
    def _detect_quartz() -> bool:
        if sys.platform != "darwin":
            return False
        try:
            import Quartz  # noqa: F401
        except ImportError:
            return False
        return True

    def sample(self) -> WindowSample | None:
        if sys.platform != "darwin":
            return None
        now = datetime.now(tz=UTC)
        app_name, bundle_id, pid = self._frontmost_app_lsappinfo()
        if not app_name:
            return None

        idle_sec = self._idle_seconds_quartz() if self._use_quartz else self._idle_seconds_ioreg()
        window_title = ""
        if self._capture_window_title and self._use_quartz and pid is not None:
            window_title = self._quartz_window_title(pid)

        return WindowSample(
            app_name=app_name,
            bundle_id=bundle_id,
            window_title=window_title,
            idle_sec=max(0.0, idle_sec),
            observed_at=now,
        )

    @staticmethod
    def _idle_seconds_quartz() -> float:
        import Quartz

        return max(
            0.0,
            float(
                Quartz.CGEventSourceSecondsSinceLastEventType(
                    Quartz.kCGEventSourceStateCombinedSessionState,
                    Quartz.kCGAnyInputEventType,
                )
            ),
        )

    @staticmethod
    def _quartz_window_title(pid: int) -> str:
        import Quartz

        options = (
            getattr(Quartz, "kCGWindowListOptionOnScreenOnly", 1)
            | getattr(Quartz, "kCGWindowListExcludeDesktopElements", 16)
        )
        copy_fn = getattr(Quartz, "CGWindowListCopyWindowInfo", None)
        if copy_fn is None:
            return ""
        windows = copy_fn(options, getattr(Quartz, "kCGNullWindowID", 0)) or []
        for win in windows:
            if int(win.get("kCGWindowOwnerPID", -1)) == pid and int(
                win.get("kCGWindowLayer", -1)
            ) == 0:
                name = str(win.get("kCGWindowName", "") or "").strip()
                if name:
                    return name
        return ""

    def _frontmost_app_lsappinfo(self) -> tuple[str, str, int | None]:
        """Read live frontmost app via LaunchServices (zero caching, zero TCC prompts)."""
        try:
            front = subprocess.run(
                [self._lsappinfo_bin, "front"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            asn = front.stdout.strip()
            if front.returncode != 0 or not asn:
                return ("", "", None)
            info = subprocess.run(
                [
                    self._lsappinfo_bin,
                    "info",
                    "-only",
                    "name",
                    "-only",
                    "bundleid",
                    "-only",
                    "pid",
                    asn,
                ],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ("", "", None)
        if info.returncode != 0:
            return ("", "", None)
        return parse_lsappinfo_output(info.stdout)

    def _idle_seconds_ioreg(self) -> float:
        try:
            proc = subprocess.run(
                [self._ioreg_bin, "-c", "IOHIDSystem"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return 0.0
        match = _HID_IDLE_RE.search(proc.stdout)
        if not match:
            return 0.0
        # HIDIdleTime is reported in nanoseconds.
        return max(0.0, int(match.group(1)) / 1_000_000_000.0)


class StaticWindowSensor:
    """Deterministic in-memory sensor for unit tests and Linux CI E2E verification."""

    def __init__(self, samples: Sequence[WindowSample | None]) -> None:
        self._samples = list(samples)
        self._index = 0

    def sample(self) -> WindowSample | None:
        if self._index >= len(self._samples):
            return None
        item = self._samples[self._index]
        self._index += 1
        return item
