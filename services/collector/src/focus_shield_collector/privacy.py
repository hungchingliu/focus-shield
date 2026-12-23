from __future__ import annotations

import hashlib
from urllib.parse import urlparse

from focus_shield_collector.config import TitleMode

BLOCKED_URL_SCHEMES = frozenset(
    {
        "chrome",
        "chrome-extension",
        "about",
        "file",
        "data",
        "javascript",
        "view-source",
        "devtools",
        "edge",
        "safari-extension",
    }
)


def extract_domain(raw_url_or_domain: str) -> str | None:
    """Extract a normalized lowercase hostname only (never path, query, or credentials).

    Returns ``None`` for blank inputs, internal browser schemes, or malformed URLs.
    """
    cleaned = raw_url_or_domain.strip()
    if not cleaned:
        return None

    lower = cleaned.lower()
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in {"http", "https"}:
            return None
        hostname = parsed.hostname
    else:
        scheme_prefix = lower.split(":", 1)[0]
        if ":" in cleaned and scheme_prefix in BLOCKED_URL_SCHEMES:
            return None
        parsed = urlparse(f"https://{cleaned}")
        hostname = parsed.hostname

    if not hostname:
        return None

    domain = hostname.lower().strip(".")
    if domain.startswith("www.") and len(domain) > 4:
        domain = domain[4:]
    return domain or None


def sanitize_title(title: str, mode: TitleMode) -> str:
    """Apply privacy-by-design window/tab title transformation."""
    cleaned = title.strip()
    if not cleaned or mode == TitleMode.REDACT:
        return ""
    if mode == TitleMode.HASH:
        digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
        return f"sha256:{digest}"
    return cleaned[:256]


class PrivacyFilter:
    """Centralized privacy gate for both macOS window samples and Chrome tab intervals."""

    def __init__(
        self,
        *,
        denylist_apps: list[str],
        denylist_domains: list[str],
        title_mode: TitleMode = TitleMode.HASH,
    ) -> None:
        self._denied_apps = frozenset(app.strip().lower() for app in denylist_apps if app.strip())
        self._denied_domains = tuple(
            dom.strip().lower().lstrip(".") for dom in denylist_domains if dom.strip()
        )
        self._title_mode = title_mode

    def is_app_denied(self, app_name: str) -> bool:
        return app_name.strip().lower() in self._denied_apps

    def is_domain_denied(self, domain: str) -> bool:
        norm = domain.strip().lower().lstrip(".")
        if not norm:
            return True
        return any(
            norm == denied or norm.endswith(f".{denied}") for denied in self._denied_domains
        )

    def sanitize_title(self, title: str) -> str:
        return sanitize_title(title, self._title_mode)
