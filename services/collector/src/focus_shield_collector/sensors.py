from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

_HID_IDLE_RE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)')
_LS_DISPLAY_NAME_RE = re.compile(r'"LSDisplayName"\s*=\s*"([^"]*)"')
_LS_BUNDLE_ID_RE = re.compile(r'"CFBundleIdentifier"\s*=\s*"([^"]*)"')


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


class MacOSWindowSensor:
    """Native macOS foreground window & hardware idle sensor.

    Uses ``AppKit.NSWorkspace`` and ``Quartz.CGEventSourceSecondsSinceLastEventType``
    when ``pyobjc`` is installed (zero subprocess overhead, zero special macOS permissions).
    Automatically falls back to stdlib macOS CLI utilities (``lsappinfo`` + ``ioreg``)
    with zero Accessibility or Screen Recording prompts if ``pyobjc`` is not installed.
    """

    def __init__(self, *, capture_window_title: bool = False) -> None:
        self._capture_window_title = capture_window_title
        self._use_pyobjc = self._detect_pyobjc()

    @staticmethod
    def _detect_pyobjc() -> bool:
        if sys.platform != "darwin":
            return False
        try:
            import AppKit  # noqa: F401
            import Quartz  # noqa: F401
        except ImportError:
            return False
        return True

    def sample(self) -> WindowSample | None:
        if sys.platform != "darwin":
            return None
        now = datetime.now(tz=UTC)
        if self._use_pyobjc:
            return self._sample_pyobjc(now)
        return self._sample_cli(now)

    def _sample_pyobjc(self, now: datetime) -> WindowSample | None:
        import AppKit
        import Quartz

        workspace = AppKit.NSWorkspace.sharedWorkspace()
        front_app = workspace.frontmostApplication()
        if front_app is None:
            return None

        app_name = str(front_app.localizedName() or "").strip()
        bundle_id = str(front_app.bundleIdentifier() or "").strip()
        if not app_name:
            return None

        idle_sec = float(
            Quartz.CGEventSourceSecondsSinceLastEventType(
                Quartz.kCGEventSourceStateCombinedSessionState,
                Quartz.kCGAnyInputEventType,
            )
        )

        window_title = ""
        if self._capture_window_title:
            pid = int(front_app.processIdentifier())
            window_title = self._pyobjc_window_title(Quartz, pid)

        return WindowSample(
            app_name=app_name,
            bundle_id=bundle_id,
            window_title=window_title,
            idle_sec=max(0.0, idle_sec),
            observed_at=now,
        )

    @staticmethod
    def _pyobjc_window_title(quartz_mod: object, pid: int) -> str:
        options = (
            getattr(quartz_mod, "kCGWindowListOptionOnScreenOnly", 1)
            | getattr(quartz_mod, "kCGWindowListExcludeDesktopElements", 16)
        )
        copy_fn = getattr(quartz_mod, "CGWindowListCopyWindowInfo", None)
        if copy_fn is None:
            return ""
        windows = copy_fn(options, getattr(quartz_mod, "kCGNullWindowID", 0)) or []
        for win in windows:
            if int(win.get("kCGWindowOwnerPID", -1)) == pid and int(
                win.get("kCGWindowLayer", -1)
            ) == 0:
                name = str(win.get("kCGWindowName", "") or "").strip()
                if name:
                    return name
        return ""

    def _sample_cli(self, now: datetime) -> WindowSample | None:
        app_name, bundle_id = self._frontmost_app_lsappinfo()
        if not app_name:
            return None
        idle_sec = self._idle_seconds_ioreg()
        return WindowSample(
            app_name=app_name,
            bundle_id=bundle_id,
            window_title="",
            idle_sec=idle_sec,
            observed_at=now,
        )

    @staticmethod
    def _frontmost_app_lsappinfo() -> tuple[str, str]:
        """Read frontmost app via macOS LaunchServices (zero Accessibility/Automation prompts)."""
        try:
            front = subprocess.run(
                ["lsappinfo", "front"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            asn = front.stdout.strip()
            if front.returncode != 0 or not asn:
                return ("", "")
            info = subprocess.run(
                ["lsappinfo", "info", "-only", "name", "-only", "bundleid", asn],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ("", "")
        if info.returncode != 0:
            return ("", "")
        name_match = _LS_DISPLAY_NAME_RE.search(info.stdout)
        bundle_match = _LS_BUNDLE_ID_RE.search(info.stdout)
        name = name_match.group(1).strip() if name_match else ""
        bundle = bundle_match.group(1).strip() if bundle_match else ""
        return (name, bundle)

    @staticmethod
    def _idle_seconds_ioreg() -> float:
        try:
            proc = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem"],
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
