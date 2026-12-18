from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from focus_shield.contracts import RawActivityEvent, split_event_at_utc_midnight
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.privacy import PrivacyFilter
from focus_shield_collector.sensors import WindowSample

SOURCE_MACOS_WINDOW = "macos-window"
SOURCE_BROWSER_EXT = "browser-ext"


def build_deterministic_event_id(
    *,
    device_id: str,
    source: str,
    app_name: str,
    started_at: datetime,
    ended_at: datetime,
) -> UUID:
    """Derive a stable UUIDv5 so retries across HTTP/S3 remain idempotent in ClickHouse."""
    key = (
        f"focus-shield:collector:{device_id}:{source}:{app_name}:"
        f"{started_at.astimezone(UTC).isoformat()}:{ended_at.astimezone(UTC).isoformat()}"
    )
    return uuid5(NAMESPACE_URL, key)


@dataclass
class _OpenSession:
    app_name: str
    bundle_id: str
    title: str
    started_at: datetime
    last_seen_at: datetime


class SessionAggregator:
    """Coalesces periodic macOS window samples into canonical ``RawActivityEvent`` intervals."""

    def __init__(
        self,
        *,
        device_id: str,
        device_name: str,
        privacy: PrivacyFilter,
        categorizer: ActivityCategorizer,
        idle_threshold_sec: int = 120,
        min_session_sec: int = 3,
        max_chunk_sec: int = 300,
        dedupe_browser_apps: bool = True,
        browser_ext_active_ttl_sec: int = 120,
        browser_app_names: list[str] | None = None,
    ) -> None:
        self._device_id = device_id
        self._device_name = device_name
        self._privacy = privacy
        self._categorizer = categorizer
        self._idle_threshold_sec = idle_threshold_sec
        self._min_session_sec = min_session_sec
        self._max_chunk_sec = max_chunk_sec
        self._dedupe_browser_apps = dedupe_browser_apps
        self._browser_ext_active_ttl_sec = browser_ext_active_ttl_sec
        self._browser_apps = frozenset(
            name.strip().lower() for name in (browser_app_names or []) if name.strip()
        )
        self._active: _OpenSession | None = None
        self._last_browser_ext_seen: datetime | None = None

    def mark_browser_extension_active(self, observed_at: datetime | None = None) -> None:
        """Record a recent heartbeat from ``browser-ext`` so Chrome isn't double-counted."""
        self._last_browser_ext_seen = (observed_at or datetime.now(tz=UTC)).astimezone(UTC)

    def _is_browser_ext_active(self, now: datetime) -> bool:
        if not self._dedupe_browser_apps or self._last_browser_ext_seen is None:
            return False
        delta = (now - self._last_browser_ext_seen).total_seconds()
        return 0.0 <= delta <= self._browser_ext_active_ttl_sec

    def _should_suppress_browser_app(self, app_name: str, now: datetime) -> bool:
        return (
            app_name.strip().lower() in self._browser_apps
            and self._is_browser_ext_active(now)
        )

    def _finalize(self, session: _OpenSession, ended_at: datetime) -> list[RawActivityEvent]:
        end_utc = ended_at.astimezone(UTC)
        start_utc = session.started_at.astimezone(UTC)
        duration_sec = round((end_utc - start_utc).total_seconds())
        if duration_sec < self._min_session_sec:
            return []

        category = self._categorizer.categorize_app(session.app_name)
        metadata: dict[str, object] = {"collector": "macos-edge-agent"}
        if session.bundle_id:
            metadata["bundle_id"] = session.bundle_id

        event = RawActivityEvent(
            event_id=build_deterministic_event_id(
                device_id=self._device_id,
                source=SOURCE_MACOS_WINDOW,
                app_name=session.app_name,
                started_at=start_utc,
                ended_at=end_utc,
            ),
            source=SOURCE_MACOS_WINDOW,
            device_id=self._device_id,
            device_name=self._device_name,
            app_name=session.app_name,
            title=session.title,
            category=category,
            started_at=start_utc,
            ended_at=end_utc,
            duration_sec=duration_sec,
            metadata=metadata,
        )
        return split_event_at_utc_midnight(event)

    def observe(self, sample: WindowSample | None) -> list[RawActivityEvent]:
        """Process one sensor sample and return any newly finalized canonical intervals."""
        if sample is None:
            return self.flush()

        now = sample.observed_at.astimezone(UTC)

        # Idle, denylisted app, or Chrome suppressed while browser-ext owns domain granularity.
        if (
            sample.idle_sec >= self._idle_threshold_sec
            or self._privacy.is_app_denied(sample.app_name)
            or self._should_suppress_browser_app(sample.app_name, now)
        ):
            return self.flush(ended_at=now)

        sanitized_title = self._privacy.sanitize_title(sample.window_title)

        if self._active is None:
            self._active = _OpenSession(
                app_name=sample.app_name,
                bundle_id=sample.bundle_id,
                title=sanitized_title,
                started_at=now,
                last_seen_at=now,
            )
            return []

        same_app = (
            self._active.app_name == sample.app_name
            and self._active.title == sanitized_title
        )
        elapsed_since_start = (now - self._active.started_at).total_seconds()
        gap_since_last = (now - self._active.last_seen_at).total_seconds()

        # Detect laptop sleep gap (> idle threshold): close at last_seen_at, start fresh at now.
        if gap_since_last > self._idle_threshold_sec:
            emitted = self._finalize(self._active, self._active.last_seen_at)
            self._active = _OpenSession(
                app_name=sample.app_name,
                bundle_id=sample.bundle_id,
                title=sanitized_title,
                started_at=now,
                last_seen_at=now,
            )
            return emitted

        if same_app and elapsed_since_start < self._max_chunk_sec:
            self._active.last_seen_at = now
            return []

        # Either switched app or hit max_chunk_sec boundary -> emit closed interval & roll over.
        emitted = self._finalize(self._active, now)
        self._active = _OpenSession(
            app_name=sample.app_name,
            bundle_id=sample.bundle_id,
            title=sanitized_title,
            started_at=now,
            last_seen_at=now,
        )
        return emitted

    def flush(self, *, ended_at: datetime | None = None) -> list[RawActivityEvent]:
        """Close and emit any currently open session (e.g., on idle or graceful shutdown)."""
        if self._active is None:
            return []
        session = self._active
        self._active = None
        close_at = ended_at.astimezone(UTC) if ended_at is not None else session.last_seen_at
        if close_at <= session.started_at:
            return []
        return self._finalize(session, close_at)
