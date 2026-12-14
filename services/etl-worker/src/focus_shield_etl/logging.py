from __future__ import annotations

import logging
import sys

import structlog


def configure_logging(
    service_name: str = "focus-shield-etl-worker",
) -> structlog.stdlib.BoundLogger:
    """Configure structured JSON logging per SPEC.md Section 8.1."""
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=logging.INFO,
        force=True,
    )
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
            structlog.stdlib.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )
    logger: structlog.stdlib.BoundLogger = structlog.stdlib.get_logger()
    return logger.bind(service=service_name, batch_id=None, source=None)
