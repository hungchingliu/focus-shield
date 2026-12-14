from __future__ import annotations

import logging
import sys

import structlog


def configure_logging(
    service_name: str = "focus-shield-airflow",
) -> structlog.stdlib.BoundLogger:
    """Configure structured JSON logging without clobbering Airflow's root handlers."""
    stdlib_logger = logging.getLogger(service_name)
    stdlib_logger.setLevel(logging.INFO)
    if not stdlib_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        stdlib_logger.addHandler(handler)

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
    logger: structlog.stdlib.BoundLogger = structlog.stdlib.get_logger(service_name)
    return logger.bind(service=service_name, batch_id=None, source=None)
