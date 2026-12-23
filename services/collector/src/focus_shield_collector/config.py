from __future__ import annotations

import os
import platform
import secrets
import socket
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TitleMode(StrEnum):
    """How window/tab titles are sanitized before persisting or shipping."""

    HASH = "hash"
    REDACT = "redact"
    RAW = "raw"


class TransportMode(StrEnum):
    """Upstream telemetry shipping mode."""

    HYBRID = "hybrid"
    HTTP = "http"
    S3 = "s3"


DEFAULT_CONFIG_DIR = Path.home() / ".focus-shield"
DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_DIR / "config.toml"
DEFAULT_SPOOL_PATH = DEFAULT_CONFIG_DIR / "spool.db"
DEFAULT_IOS_KNOWLEDGE_DB_PATH = (
    Path.home() / "Library" / "Application Support" / "Knowledge" / "knowledgeC.db"
)
DEFAULT_IOS_BIOME_REMOTE_DIR = (
    Path.home() / "Library" / "Biome" / "streams" / "restricted" / "App.InFocus" / "remote"
)

DEFAULT_DENYLIST_APPS: tuple[str, ...] = (
    "1Password",
    "1Password 7",
    "Bitwarden",
    "Keychain Access",
    "KeePassXC",
    "loginwindow",
    "ScreenSaverEngine",
    "SecurityAgent",
    "CoreServicesUIAgent",
)

DEFAULT_DENYLIST_DOMAINS: tuple[str, ...] = (
    "localhost",
    "127.0.0.1",
    "accounts.google.com",
    "login.microsoftonline.com",
    "signin.aws.amazon.com",
)

DEFAULT_BROWSER_APPS: tuple[str, ...] = (
    "Google Chrome",
    "Google Chrome Canary",
    "Chromium",
)


def _default_device_id() -> str:
    host = socket.gethostname().lower().split(".")[0]
    cleaned = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in host).strip("-")
    return f"macos-{cleaned or 'workstation'}"


def _default_device_name() -> str:
    node = platform.node().split(".")[0] or "Mac"
    return f"{node} (macOS)"


class CollectorConfig(BaseModel):
    """Configuration for the FocusShield macOS Edge Collector & Local Loopback Hub."""

    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(default_factory=_default_device_id, min_length=1, max_length=128)
    device_name: str = Field(default_factory=_default_device_name, min_length=1, max_length=256)

    # Window sensor & session coalescing
    poll_interval_sec: float = Field(default=5.0, ge=1.0, le=60.0)
    idle_threshold_sec: int = Field(default=120, ge=15, le=3600)
    min_session_sec: int = Field(default=3, ge=1, le=60)
    max_chunk_sec: int = Field(default=300, ge=30, le=3600)
    capture_window_title: bool = Field(default=False)
    title_mode: TitleMode = Field(default=TitleMode.HASH)

    # Browser extension deduplication (prevents double-counting Chrome between macOS & ext)
    dedupe_browser_apps: bool = Field(default=True)
    browser_ext_active_ttl_sec: int = Field(default=120, ge=15, le=600)
    browser_app_names: list[str] = Field(default_factory=lambda: list(DEFAULT_BROWSER_APPS))

    # Privacy denylists & category overrides
    denylist_apps: list[str] = Field(default_factory=lambda: list(DEFAULT_DENYLIST_APPS))
    denylist_domains: list[str] = Field(default_factory=lambda: list(DEFAULT_DENYLIST_DOMAINS))
    app_category_overrides: dict[str, str] = Field(default_factory=dict)
    domain_category_overrides: dict[str, str] = Field(default_factory=dict)

    # Local loopback receiver for Chrome MV3 extension (always 127.0.0.1)
    local_host: str = Field(default="127.0.0.1")
    local_port: int = Field(default=47123, ge=1024, le=65535)
    local_token: str = Field(default_factory=lambda: secrets.token_urlsafe(32), min_length=16)

    # Local SQLite WAL spool
    spool_path: str = Field(default=str(DEFAULT_SPOOL_PATH))
    flush_interval_sec: float = Field(default=15.0, ge=1.0, le=300.0)
    flush_batch_size: int = Field(default=100, ge=1, le=500)

    # Upstream transports
    transport_mode: TransportMode = Field(default=TransportMode.HYBRID)
    ingest_url: str = Field(default="http://localhost:8000/v1/ingest/events")
    ingest_api_key: str = Field(default="focus-shield-ingest-dev-key")
    http_timeout_sec: float = Field(default=10.0, ge=1.0, le=60.0)

    # Cold-path direct-to-S3 fallback ($0/mo when EC2 is off)
    s3_bucket: str = Field(default="")
    aws_region: str = Field(default="ap-southeast-2")
    aws_endpoint_url: str = Field(default="")
    aws_profile: str = Field(default="")
    s3_fallback_age_sec: int = Field(default=300, ge=0, le=86400)

    # Opt-in synced iOS Screen Time via macOS CoreDuet knowledgeC.db & Biome (M9)
    enable_ios_screentime: bool = Field(default=False)
    ios_knowledge_db_path: str = Field(default=str(DEFAULT_IOS_KNOWLEDGE_DB_PATH))
    ios_biome_remote_dir: str = Field(default=str(DEFAULT_IOS_BIOME_REMOTE_DIR))
    ios_sync_interval_sec: float = Field(default=300.0, ge=30.0, le=3600.0)
    ios_include_web_usage: bool = Field(default=True)
    ios_device_name_overrides: dict[str, str] = Field(default_factory=dict)
    ios_bundle_overrides: dict[str, dict[str, str]] = Field(default_factory=dict)


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_toml_list(values: list[str]) -> str:
    if not values:
        return "[]"
    inner = ", ".join(_toml_quote(v) for v in values)
    return f"[{inner}]"


def render_config_toml(cfg: CollectorConfig) -> str:
    """Serialize CollectorConfig to clean, human-editable TOML."""
    lines = [
        "# FocusShield macOS Edge Collector configuration",
        "# Keep file permissions 0600 (contains local loopback token & ingest API key).",
        "",
        f"device_id = {_toml_quote(cfg.device_id)}",
        f"device_name = {_toml_quote(cfg.device_name)}",
        "",
        f"poll_interval_sec = {cfg.poll_interval_sec}",
        f"idle_threshold_sec = {cfg.idle_threshold_sec}",
        f"min_session_sec = {cfg.min_session_sec}",
        f"max_chunk_sec = {cfg.max_chunk_sec}",
        f"capture_window_title = {str(cfg.capture_window_title).lower()}",
        f"title_mode = {_toml_quote(cfg.title_mode.value)}",
        "",
        f"dedupe_browser_apps = {str(cfg.dedupe_browser_apps).lower()}",
        f"browser_ext_active_ttl_sec = {cfg.browser_ext_active_ttl_sec}",
        f"browser_app_names = {_format_toml_list(cfg.browser_app_names)}",
        "",
        f"denylist_apps = {_format_toml_list(cfg.denylist_apps)}",
        f"denylist_domains = {_format_toml_list(cfg.denylist_domains)}",
        "",
        f"local_host = {_toml_quote(cfg.local_host)}",
        f"local_port = {cfg.local_port}",
        f"local_token = {_toml_quote(cfg.local_token)}",
        "",
        f"spool_path = {_toml_quote(cfg.spool_path)}",
        f"flush_interval_sec = {cfg.flush_interval_sec}",
        f"flush_batch_size = {cfg.flush_batch_size}",
        "",
        f"transport_mode = {_toml_quote(cfg.transport_mode.value)}",
        f"ingest_url = {_toml_quote(cfg.ingest_url)}",
        f"ingest_api_key = {_toml_quote(cfg.ingest_api_key)}",
        f"http_timeout_sec = {cfg.http_timeout_sec}",
        "",
        f"s3_bucket = {_toml_quote(cfg.s3_bucket)}",
        f"aws_region = {_toml_quote(cfg.aws_region)}",
        f"aws_endpoint_url = {_toml_quote(cfg.aws_endpoint_url)}",
        f"aws_profile = {_toml_quote(cfg.aws_profile)}",
        f"s3_fallback_age_sec = {cfg.s3_fallback_age_sec}",
        "",
        f"enable_ios_screentime = {str(cfg.enable_ios_screentime).lower()}",
        f"ios_knowledge_db_path = {_toml_quote(cfg.ios_knowledge_db_path)}",
        f"ios_biome_remote_dir = {_toml_quote(cfg.ios_biome_remote_dir)}",
        f"ios_sync_interval_sec = {cfg.ios_sync_interval_sec}",
        f"ios_include_web_usage = {str(cfg.ios_include_web_usage).lower()}",
        "",
    ]
    if cfg.ios_device_name_overrides:
        lines.append("[ios_device_name_overrides]")
        for key, val in sorted(cfg.ios_device_name_overrides.items()):
            lines.append(f"{_toml_quote(key)} = {_toml_quote(val)}")
        lines.append("")
    if cfg.app_category_overrides:
        lines.append("[app_category_overrides]")
        for key, val in sorted(cfg.app_category_overrides.items()):
            lines.append(f"{_toml_quote(key)} = {_toml_quote(val)}")
        lines.append("")
    if cfg.domain_category_overrides:
        lines.append("[domain_category_overrides]")
        for key, val in sorted(cfg.domain_category_overrides.items()):
            lines.append(f"{_toml_quote(key)} = {_toml_quote(val)}")
        lines.append("")
    return "\n".join(lines)


def write_config(cfg: CollectorConfig, path: Path = DEFAULT_CONFIG_PATH) -> Path:
    """Persist CollectorConfig with strict 0600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_config_toml(cfg), encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def load_config(path: Path | None = None) -> CollectorConfig:
    """Load CollectorConfig from TOML file (if present) + environment overrides."""
    resolved = path or Path(os.environ.get("FOCUS_SHIELD_COLLECTOR_CONFIG", DEFAULT_CONFIG_PATH))
    data: dict[str, Any] = {}
    if resolved.exists():
        with resolved.open("rb") as fh:
            data = tomllib.load(fh)

    env_map: dict[str, tuple[str, Any]] = {
        "FOCUS_SHIELD_DEVICE_ID": ("device_id", str),
        "FOCUS_SHIELD_DEVICE_NAME": ("device_name", str),
        "FOCUS_SHIELD_TRANSPORT_MODE": ("transport_mode", str),
        "FOCUS_SHIELD_INGEST_URL": ("ingest_url", str),
        "FOCUS_SHIELD_INGEST_API_KEY": ("ingest_api_key", str),
        "FOCUS_SHIELD_S3_BUCKET": ("s3_bucket", str),
        "FOCUS_SHIELD_AWS_REGION": ("aws_region", str),
        "FOCUS_SHIELD_AWS_ENDPOINT_URL": ("aws_endpoint_url", str),
        "FOCUS_SHIELD_AWS_PROFILE": ("aws_profile", str),
        "FOCUS_SHIELD_LOCAL_PORT": ("local_port", int),
        "FOCUS_SHIELD_LOCAL_TOKEN": ("local_token", str),
        "FOCUS_SHIELD_SPOOL_PATH": ("spool_path", str),
        "FOCUS_SHIELD_ENABLE_IOS_SCREENTIME": (
            "enable_ios_screentime",
            lambda v: v.strip().lower() in {"1", "true", "yes"},
        ),
        "FOCUS_SHIELD_IOS_KNOWLEDGE_DB_PATH": ("ios_knowledge_db_path", str),
        "FOCUS_SHIELD_IOS_BIOME_REMOTE_DIR": ("ios_biome_remote_dir", str),
    }
    for env_key, (field_name, caster) in env_map.items():
        raw = os.environ.get(env_key)
        if raw is not None and raw != "":
            data[field_name] = caster(raw)

    return CollectorConfig.model_validate(data)
