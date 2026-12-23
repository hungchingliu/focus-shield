from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

LAUNCHD_LABEL = "com.focusshield.collector"
DEFAULT_PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
DEFAULT_LOG_PATH = Path.home() / "Library" / "Logs" / "focus-shield-collector.log"


def render_launchd_plist(
    *,
    executable_path: str,
    config_path: Path,
    log_path: Path = DEFAULT_LOG_PATH,
    label: str = LAUNCHD_LABEL,
) -> bytes:
    """Render a user-level macOS launchd LaunchAgent plist (no sudo required)."""
    payload: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": [
            executable_path,
            "run",
            "--config",
            str(config_path),
        ],
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "ProcessType": "Background",
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def install_launchd_agent(
    *,
    config_path: Path,
    plist_path: Path = DEFAULT_PLIST_PATH,
    log_path: Path = DEFAULT_LOG_PATH,
    load_now: bool = True,
) -> Path:
    """Write and optionally load the macOS user LaunchAgent plist."""
    executable = shutil.which("focus-shield-collector") or str(
        Path(sys.executable).parent / "focus-shield-collector"
    )
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    plist_path.write_bytes(
        render_launchd_plist(
            executable_path=executable,
            config_path=config_path,
            log_path=log_path,
        )
    )
    if load_now and sys.platform == "darwin":
        subprocess.run(["launchctl", "unload", str(plist_path)], check=False, capture_output=True)
        subprocess.run(["launchctl", "load", "-w", str(plist_path)], check=True)
    return plist_path


def uninstall_launchd_agent(
    *,
    plist_path: Path = DEFAULT_PLIST_PATH,
    unload_now: bool = True,
) -> bool:
    """Unload and remove the macOS user LaunchAgent plist."""
    if not plist_path.exists():
        return False
    if unload_now and sys.platform == "darwin":
        subprocess.run(["launchctl", "unload", "-w", str(plist_path)], check=False)
    plist_path.unlink(missing_ok=True)
    return True
