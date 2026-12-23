from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

LAUNCHD_LABEL = "com.focusshield.collector"
APP_EXECUTABLE_NAME = "FocusShieldCollector"
DEFAULT_PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
DEFAULT_LOG_PATH = Path.home() / "Library" / "Logs" / "focus-shield-collector.log"
DEFAULT_APP_BUNDLE_PATH = Path.home() / "Applications" / f"{APP_EXECUTABLE_NAME}.app"


def _c_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render_app_info_plist(
    *,
    bundle_id: str = LAUNCHD_LABEL,
    display_name: str = "FocusShield Collector",
    executable_name: str = APP_EXECUTABLE_NAME,
) -> bytes:
    """Render Info.plist for the dedicated scoped macOS .app launcher (no Dock icon)."""
    payload: dict[str, Any] = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleName": executable_name,
        "CFBundleDisplayName": display_name,
        "CFBundleExecutable": executable_name,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1",
        "LSUIElement": True,
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def render_launcher_c_source(*, collector_bin: str, config_path: Path) -> str:
    """Generate minimal C wrapper that hardcodes collector_bin + config_path.

    Ignores all CLI arguments so external callers cannot abuse the signed .app
    to execute arbitrary Python scripts, and stays alive as the parent process
    so macOS TCC attributes Full Disk Access to FocusShieldCollector.app.
    """
    bin_lit = _c_escape(collector_bin)
    cfg_lit = _c_escape(str(config_path))
    return f"""#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

static volatile pid_t g_child_pid = -1;

static void forward_signal(int sig) {{
    if (g_child_pid > 0) {{
        kill(g_child_pid, sig);
    }}
}}

int main(void) {{
    const char *collector_bin = "{bin_lit}";
    const char *config_path = "{cfg_lit}";

    signal(SIGTERM, forward_signal);
    signal(SIGINT, forward_signal);

    pid_t pid = fork();
    if (pid < 0) {{
        perror("fork");
        return 1;
    }}
    if (pid == 0) {{
        char *const argv[] = {{
            (char *)collector_bin,
            (char *)"run",
            (char *)"--config",
            (char *)config_path,
            NULL
        }};
        execv(collector_bin, argv);
        perror("execv");
        _exit(127);
    }}

    g_child_pid = pid;
    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {{
        continue;
    }}
    if (WIFEXITED(status)) {{
        return WEXITSTATUS(status);
    }}
    return 1;
}}
"""


def resolve_collector_executable() -> str:
    """Locate the installed focus-shield-collector entrypoint."""
    venv_candidate = Path(sys.executable).parent / "focus-shield-collector"
    if venv_candidate.exists():
        return str(venv_candidate)
    return shutil.which("focus-shield-collector") or str(venv_candidate)


def build_macos_app_bundle(
    *,
    config_path: Path,
    app_path: Path = DEFAULT_APP_BUNDLE_PATH,
    bundle_id: str = LAUNCHD_LABEL,
) -> Path:
    """Compile and ad-hoc sign ~/Applications/FocusShieldCollector.app (macOS only)."""
    if sys.platform != "darwin":
        raise RuntimeError("FocusShieldCollector.app bundle can only be built on macOS")

    clang = shutil.which("clang")
    codesign = shutil.which("codesign")
    if not clang or not codesign:
        raise RuntimeError(
            "Xcode Command Line Tools (clang & codesign) are required. "
            "Run: xcode-select --install"
        )

    collector_bin = resolve_collector_executable()
    contents_dir = app_path / "Contents"
    macos_dir = contents_dir / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)
    binary_out = macos_dir / APP_EXECUTABLE_NAME

    (contents_dir / "Info.plist").write_bytes(
        render_app_info_plist(bundle_id=bundle_id, executable_name=APP_EXECUTABLE_NAME)
    )

    with tempfile.TemporaryDirectory(prefix="focus-shield-app-build-") as tmpdir:
        src_path = Path(tmpdir) / "launcher.c"
        src_path.write_text(
            render_launcher_c_source(collector_bin=collector_bin, config_path=config_path),
            encoding="utf-8",
        )
        subprocess.run(
            [clang, "-O2", "-Wall", "-Wextra", "-o", str(binary_out), str(src_path)],
            check=True,
        )

    subprocess.run(
        [
            codesign,
            "--force",
            "--deep",
            "--sign",
            "-",
            "--identifier",
            bundle_id,
            str(app_path),
        ],
        check=True,
    )
    return app_path


def render_launchd_plist(
    *,
    executable_path: str,
    config_path: Path,
    log_path: Path = DEFAULT_LOG_PATH,
    label: str = LAUNCHD_LABEL,
    program_arguments: list[str] | None = None,
    associated_bundle_id: str | None = None,
) -> bytes:
    """Render a user-level macOS launchd LaunchAgent plist (no sudo required)."""
    args = program_arguments or [
        executable_path,
        "run",
        "--config",
        str(config_path),
    ]
    payload: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "ProcessType": "Background",
    }
    if associated_bundle_id:
        payload["AssociatedBundleIdentifiers"] = [associated_bundle_id]
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def install_launchd_agent(
    *,
    config_path: Path,
    plist_path: Path = DEFAULT_PLIST_PATH,
    log_path: Path = DEFAULT_LOG_PATH,
    load_now: bool = True,
    use_app_bundle: bool = False,
    app_path: Path = DEFAULT_APP_BUNDLE_PATH,
) -> Path:
    """Write and optionally load the macOS user LaunchAgent plist."""
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    if use_app_bundle:
        built_app = build_macos_app_bundle(config_path=config_path, app_path=app_path)
        launcher_bin = str(built_app / "Contents" / "MacOS" / APP_EXECUTABLE_NAME)
        plist_bytes = render_launchd_plist(
            executable_path=launcher_bin,
            config_path=config_path,
            log_path=log_path,
            program_arguments=[launcher_bin],
            associated_bundle_id=LAUNCHD_LABEL,
        )
    else:
        executable = resolve_collector_executable()
        plist_bytes = render_launchd_plist(
            executable_path=executable,
            config_path=config_path,
            log_path=log_path,
        )

    plist_path.write_bytes(plist_bytes)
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
