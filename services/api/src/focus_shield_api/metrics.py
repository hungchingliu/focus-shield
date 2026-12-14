from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest


class ApiMetrics:
    """Prometheus metrics for FastAPI per SPEC.md Section 8.2."""

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.requests_total = Counter(
            "focus_shield_api_requests_total",
            "Total HTTP requests served by FocusShield API.",
            labelnames=("method", "path", "status_code"),
            registry=self.registry,
        )
        self.request_duration_seconds = Histogram(
            "focus_shield_api_request_duration_seconds",
            "HTTP request latency in seconds for FocusShield API.",
            labelnames=("method", "path"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
            registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
