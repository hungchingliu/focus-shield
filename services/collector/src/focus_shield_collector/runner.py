from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import structlog

from focus_shield_collector.aggregator import SOURCE_MACOS_WINDOW, SessionAggregator
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import CollectorConfig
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
        iterations = 0
        try:
            while not self._stop_event.is_set():
                self.poll_once()
                now_mono = time.monotonic()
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
