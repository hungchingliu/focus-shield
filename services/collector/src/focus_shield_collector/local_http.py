from __future__ import annotations

import hmac
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from focus_shield.contracts import RawActivityEvent, split_event_at_utc_midnight
from focus_shield_collector.aggregator import SOURCE_BROWSER_EXT, build_deterministic_event_id
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.privacy import PrivacyFilter, extract_domain
from focus_shield_collector.spool import SQLiteSpool


class BrowserIntervalInput(BaseModel):
    """Domain-level browser interval posted by the Chrome MV3 extension over loopback."""

    model_config = ConfigDict(extra="ignore")

    domain: str = Field(default="", max_length=512)
    url: str = Field(default="", max_length=2048)
    title: str = Field(default="", max_length=512)
    started_at: datetime
    ended_at: datetime
    incognito: bool = False


class BrowserEventsBatchRequest(BaseModel):
    """Batch request envelope accepted by POST http://127.0.0.1:<port>/v1/browser-events."""

    model_config = ConfigDict(extra="forbid")

    events: list[BrowserIntervalInput] = Field(..., min_length=1, max_length=200)


def convert_browser_batch(
    batch: BrowserEventsBatchRequest,
    *,
    device_id: str,
    device_name: str,
    privacy: PrivacyFilter,
    categorizer: ActivityCategorizer,
    min_session_sec: int = 3,
) -> tuple[list[RawActivityEvent], int]:
    """Validate, privacy-filter, and normalize Chrome intervals into canonical RawActivityEvents."""
    normalized: list[RawActivityEvent] = []
    dropped = 0

    for item in batch.events:
        if item.incognito:
            dropped += 1
            continue

        raw_target = item.domain or item.url
        domain = extract_domain(raw_target)
        if domain is None or privacy.is_domain_denied(domain):
            dropped += 1
            continue

        if item.started_at.tzinfo is None or item.ended_at.tzinfo is None:
            dropped += 1
            continue

        start_utc = item.started_at.astimezone(UTC)
        end_utc = item.ended_at.astimezone(UTC)
        duration_sec = round((end_utc - start_utc).total_seconds())
        if duration_sec < min_session_sec or duration_sec > 86400:
            dropped += 1
            continue

        category = categorizer.categorize_domain(domain)
        sanitized_title = privacy.sanitize_title(item.title)
        event = RawActivityEvent(
            event_id=build_deterministic_event_id(
                device_id=device_id,
                source=SOURCE_BROWSER_EXT,
                app_name=domain,
                started_at=start_utc,
                ended_at=end_utc,
            ),
            source=SOURCE_BROWSER_EXT,
            device_id=device_id,
            device_name=device_name,
            app_name=domain,
            title=sanitized_title,
            category=category,
            started_at=start_utc,
            ended_at=end_utc,
            duration_sec=duration_sec,
            metadata={"collector": "chrome-mv3-ext", "domain": domain},
        )
        normalized.extend(split_event_at_utc_midnight(event))

    return normalized, dropped


class LocalLoopbackServer:
    """Loopback-only HTTP receiver (127.0.0.1) bridging Chrome MV3 -> SQLite WAL spool."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        local_token: str,
        device_id: str,
        device_name: str,
        spool: SQLiteSpool,
        privacy: PrivacyFilter,
        categorizer: ActivityCategorizer,
        min_session_sec: int = 3,
        on_browser_activity: Callable[[], None] | None = None,
        status_provider: Callable[[], dict[str, Any]] | None = None,
        mac_backfill_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        logger: structlog.stdlib.BoundLogger | None = None,
    ) -> None:
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError(
                f"LocalLoopbackServer must bind to loopback only (got {host!r})"
            )
        self._host = host
        self._port = port
        self._local_token = local_token
        self._device_id = device_id
        self._device_name = device_name
        self._spool = spool
        self._privacy = privacy
        self._categorizer = categorizer
        self._min_session_sec = min_session_sec
        self._on_browser_activity = on_browser_activity
        self._status_provider = status_provider
        self._mac_backfill_handler = mac_backfill_handler
        self._logger = logger
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])
        return self._port

    def dispatch_request(
        self,
        *,
        method: str,
        path: str,
        authorization: str = "",
        raw_body: bytes = b"",
    ) -> tuple[int, dict[str, Any]]:
        """Pure in-process request dispatcher (allows socket-free unit testing)."""
        if method == "GET":
            if path == "/health":
                stats = self._spool.stats()
                extra = self._status_provider() if self._status_provider else {}
                expected = f"Bearer {self._local_token}"
                auth_valid = bool(authorization) and hmac.compare_digest(authorization, expected)
                return (
                    int(HTTPStatus.OK),
                    {
                        "status": "ok",
                        "auth_valid": auth_valid,
                        "device_id": self._device_id,
                        "pending_events": stats.pending_count,
                        "acked_events": stats.acked_count,
                        **extra,
                    },
                )
            return (int(HTTPStatus.NOT_FOUND), {"error": "not_found"})

        if method == "POST":
            expected = f"Bearer {self._local_token}"
            if path == "/v1/backfill-mac":
                if not hmac.compare_digest(authorization, expected):
                    return (int(HTTPStatus.UNAUTHORIZED), {"error": "invalid_local_token"})
                if self._mac_backfill_handler is None:
                    return (int(HTTPStatus.NOT_FOUND), {"error": "backfill_unavailable"})
                try:
                    req_obj = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                    if not isinstance(req_obj, dict):
                        raise ValueError("JSON object expected")
                    result = self._mac_backfill_handler(req_obj)
                    return (int(HTTPStatus.OK), result)
                except Exception as exc:
                    return (int(HTTPStatus.BAD_REQUEST), {"error": str(exc)})

            if path != "/v1/browser-events":
                return (int(HTTPStatus.NOT_FOUND), {"error": "not_found"})

            if not hmac.compare_digest(authorization, expected):
                return (int(HTTPStatus.UNAUTHORIZED), {"error": "invalid_local_token"})

            if len(raw_body) == 0 or len(raw_body) > 1_048_576:
                return (int(HTTPStatus.BAD_REQUEST), {"error": "invalid_payload_size"})

            try:
                batch = BrowserEventsBatchRequest.model_validate_json(raw_body)
            except ValidationError as exc:
                return (
                    int(HTTPStatus.BAD_REQUEST),
                    {"error": "invalid_payload", "detail": str(exc)},
                )

            if self._on_browser_activity is not None:
                self._on_browser_activity()

            events, dropped = convert_browser_batch(
                batch,
                device_id=self._device_id,
                device_name=self._device_name,
                privacy=self._privacy,
                categorizer=self._categorizer,
                min_session_sec=self._min_session_sec,
            )
            accepted = self._spool.enqueue(events)
            if self._logger is not None:
                self._logger.info(
                    "browser_events_received",
                    source=SOURCE_BROWSER_EXT,
                    accepted=accepted,
                    dropped=dropped,
                )
            return (int(HTTPStatus.ACCEPTED), {"accepted": accepted, "dropped": dropped})

        return (int(HTTPStatus.METHOD_NOT_ALLOWED), {"error": "method_not_allowed"})

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                # Silence stdlib stderr print logging; emit structured logs instead.
                return

            def _send_cors_headers(self) -> None:
                origin = self.headers.get("Origin", "")
                if origin.startswith("chrome-extension://") or origin.startswith(
                    "http://127.0.0.1"
                ):
                    self.send_header("Access-Control-Allow-Origin", origin)
                else:
                    self.send_header("Access-Control-Allow-Origin", "chrome-extension://*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")

            def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status_code)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(HTTPStatus.NO_CONTENT)
                self._send_cors_headers()
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                status_code, payload = outer.dispatch_request(
                    method="GET",
                    path=self.path,
                    authorization=self.headers.get("Authorization", ""),
                )
                self._send_json(status_code, payload)

            def do_POST(self) -> None:  # noqa: N802
                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_content_length"})
                    return
                raw_body = self.rfile.read(max(0, min(content_length, 1_048_577)))
                status_code, payload = outer.dispatch_request(
                    method="POST",
                    path=self.path,
                    authorization=self.headers.get("Authorization", ""),
                    raw_body=raw_body,
                )
                self._send_json(status_code, payload)

        return Handler

    def start(self) -> None:
        if self._server is not None:
            return
        self._server = ThreadingHTTPServer((self._host, self._port), self._build_handler())
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="focus-shield-loopback-http",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
