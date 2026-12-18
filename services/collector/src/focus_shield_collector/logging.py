from __future__ import annotations

import logging
import sys

import structlog


def configure_logging(
    service_name: str = "focus-shield-collector",
) -> structlog.stdlib.BoundLogger:
    """Configure structured JSON logging matching FocusShield repo standards."""
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(service_name).bind(
        service=service_name,
        batch_id="",
        source="",
    )
    return logger
