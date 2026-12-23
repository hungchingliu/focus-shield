from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import structlog

from focus_shield_collector.aggregator import SOURCE_MACOS_WINDOW, SessionAggregator
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import CollectorConfig
from focus_shield_collector.ios_knowledge import (
    IOS_WATERMARK_STATE_KEY,
    SOURCE_IOS_SCREENTIME,
    read_ios_screentime_events,
)
from focus_shield_collector.local_http import LocalLoopbackServer
from focus_shield_collector.privacy import PrivacyFilter
from focus_shield_collector.sensors import MacOSWindowSensor, WindowSensor
from focus_shield_collector.spool import SQLiteSpool
from focus_shield_collector.transport import (
    DeliveryResult,
    EventTransport,
    HybridTransport,
    TransportError,
    build_transport,
)


class CollectorRunner:
    """Coordinates macOS window polling, Chrome loopback HTTP, SQLite WAL spool, and shipping."""

    def __init__(
        self,
        *,
        config: CollectorConfig,
        logger: structlog.stdlib.BoundLogger,
        sensor: WindowSensor | None = None,
        spool: SQLiteSpool | None = None,
        transport: EventTransport | None = None,
        enable_loopback: bool = True,
    ) -> None:
        self._cfg = config
        self._logger = logger
        self._privacy = PrivacyFilter(
            denylist_apps=config.denylist_apps,
            denylist_domains=config.denylist_domains,
            title_mode=config.title_mode,
        )
        self._categorizer = ActivityCategorizer(
            app_overrides=config.app_category_overrides,
            domain_overrides=config.domain_category_overrides,
        )
        self._aggregator = SessionAggregator(
            device_id=config.device_id,
            device_name=config.device_name,
            privacy=self._privacy,
            categorizer=self._categorizer,
            idle_threshold_sec=config.idle_threshold_sec,
            min_session_sec=config.min_session_sec,
            max_chunk_sec=config.max_chunk_sec,
            dedupe_browser_apps=config.dedupe_browser_apps,
            browser_ext_active_ttl_sec=config.browser_ext_active_ttl_sec,
            browser_app_names=config.browser_app_names,
        )
        self._sensor: WindowSensor = sensor or MacOSWindowSensor(
            capture_window_title=config.capture_window_title
        )
        self._spool = spool or SQLiteSpool(Path(config.spool_path))
        self._owns_spool = spool is None
        self._transport: EventTransport = transport or build_transport(config, logger=logger)
        self._stop_event = threading.Event()
        self._last_flush_transport = ""
        self._last_flush_error = ""
        self._loopback: LocalLoopbackServer | None = (
            LocalLoopbackServer(
                host=config.local_host,
                port=config.local_port,
                local_token=config.local_token,
                device_id=config.device_id,
                device_name=config.device_name,
                spool=self._spool,
                privacy=self._privacy,
                categorizer=self._categorizer,
                min_session_sec=config.min_session_sec,
                on_browser_activity=self._aggregator.mark_browser_extension_active,
                status_provider=self._status_snapshot,
                logger=logger,
            )
            if enable_loopback
            else None
        )

    @property
    def loopback_port(self) -> int:
        return self._loopback.bound_port if self._loopback is not None else self._cfg.local_port

    def _status_snapshot(self) -> dict[str, Any]:
        return {
            "transport_mode": self._cfg.transport_mode.value,
            "last_flush_transport": self._last_flush_transport,
            "last_flush_error": self._last_flush_error,
        }

    def poll_once(self) -> int:
        """Capture one window sample, coalesce, and enqueue any finalized intervals."""
        sample = self._sensor.sample()
        emitted = self._aggregator.observe(sample)
        if not emitted:
            return 0
        count = self._spool.enqueue(emitted)
        self._logger.info(
            "macos_window_intervals_spooled",
            source=SOURCE_MACOS_WINDOW,
            count=count,
        )
        return count

    def sync_ios_once(
        self,
        *,
        db_path: Path | None = None,
        since_days: int | None = None,
        reset_watermark: bool = False,
    ) -> dict[str, Any]:
        """Read new synced iOS Screen Time rows from knowledgeC.db and enqueue them."""
        resolved_path = db_path or Path(self._cfg.ios_knowledge_db_path).expanduser()
        raw_wm = None if (reset_watermark or since_days is not None) else self._spool.get_state(
            IOS_WATERMARK_STATE_KEY
        )
        since_pk = int(raw_wm) if raw_wm and raw_wm.isdigit() else 0

        try:
            result = read_ios_screentime_events(
                db_path=resolved_path,
                privacy=self._privacy,
                categorizer=self._categorizer,
                since_pk=since_pk,
                since_days=since_days,
                include_web_usage=self._cfg.ios_include_web_usage,
                min_session_sec=self._cfg.min_session_sec,
                device_name_overrides=self._cfg.ios_device_name_overrides,
                bundle_overrides=self._cfg.ios_bundle_overrides,
            )
        except (FileNotFoundError, PermissionError, OSError) as exc:
            self._logger.warning(
                "ios_screentime_sync_skipped",
                source=SOURCE_IOS_SCREENTIME,
                db_path=str(resolved_path),
                error=str(exc),
            )
            return {
                "status": "skipped",
                "error": str(exc),
                "enqueued": 0,
                "rows_scanned": 0,
                "rows_dropped": 0,
                "devices_seen": [],
            }

        enqueued = self._spool.enqueue(result.events)
        prev_wm_str = self._spool.get_state(IOS_WATERMARK_STATE_KEY)
        prev_wm = int(prev_wm_str) if prev_wm_str and prev_wm_str.isdigit() else 0
        new_wm = result.max_pk if reset_watermark else max(prev_wm, result.max_pk)
        if new_wm > 0:
            self._spool.set_state(IOS_WATERMARK_STATE_KEY, str(new_wm))

        if enqueued > 0 or result.rows_scanned > 0:
            self._logger.info(
                "ios_screentime_synced",
                source=SOURCE_IOS_SCREENTIME,
                enqueued=enqueued,
                rows_scanned=result.rows_scanned,
                rows_dropped=result.rows_dropped,
                watermark_z_pk=new_wm,
                devices_seen=result.devices_seen,
            )
        return {
            "status": "ok",
            "enqueued": enqueued,
            "rows_scanned": result.rows_scanned,
            "rows_dropped": result.rows_dropped,
            "watermark_z_pk": new_wm,
            "devices_seen": result.devices_seen,
        }

    def flush_spool_once(
        self,
        *,
        ignore_backoff: bool = False,
        force_s3_fallback: bool = False,
    ) -> DeliveryResult | None:
        """Drain up to ``flush_batch_size`` pending events from the SQLite WAL spool."""
        pending = self._spool.fetch_pending(
            limit=self._cfg.flush_batch_size,
            ignore_backoff=ignore_backoff,
        )
        if not pending:
            return None

        row_ids = [ev.row_id for ev in pending]
        try:
            if isinstance(self._transport, HybridTransport):
                result = self._transport.deliver(
                    pending,
                    force_s3_fallback=force_s3_fallback,
                )
            else:
                result = self._transport.deliver(pending)
        except TransportError as exc:
            self._last_flush_error = str(exc)
            self._spool.mark_failed(row_ids, error=str(exc))
            self._logger.warning(
                "collector_flush_deferred",
                pending_batch=len(pending),
                error=str(exc),
            )
            return None

        self._spool.mark_acked(row_ids)
        self._last_flush_transport = result.transport
        self._last_flush_error = ""
        self._logger.info(
            "collector_flush_succeeded",
            transport=result.transport,
            delivered_count=result.delivered_count,
            details=result.details,
        )
        return result

    def stop(self) -> None:
        self._stop_event.set()

    def run_forever(self, *, max_iterations: int | None = None) -> None:
        """Run the collector loop + loopback HTTP server until stopped."""
        if self._loopback is not None:
            self._loopback.start()
        self._logger.info(
            "collector_started",
            device_id=self._cfg.device_id,
            transport_mode=self._cfg.transport_mode.value,
            local_endpoint=f"http://{self._cfg.local_host}:{self.loopback_port}",
            spool_path=self._cfg.spool_path,
        )

        last_flush = time.monotonic()
        last_ios_sync = 0.0
        iterations = 0
        try:
            while not self._stop_event.is_set():
                self.poll_once()
                now_mono = time.monotonic()
                if self._cfg.enable_ios_screentime and (
                    last_ios_sync == 0.0
                    or (now_mono - last_ios_sync) >= self._cfg.ios_sync_interval_sec
                ):
                    self.sync_ios_once()
                    last_ios_sync = now_mono
                if (now_mono - last_flush) >= self._cfg.flush_interval_sec:
                    self.flush_spool_once()
                    last_flush = now_mono

                iterations += 1
                if max_iterations is not None and iterations >= max_iterations:
                    break
                self._stop_event.wait(timeout=self._cfg.poll_interval_sec)
        finally:
            final_events = self._aggregator.flush()
            if final_events:
                self._spool.enqueue(final_events)
            self.flush_spool_once(ignore_backoff=True)
            if self._loopback is not None:
                self._loopback.stop()
            if self._owns_spool:
                self._spool.close()
            self._logger.info("collector_stopped")
