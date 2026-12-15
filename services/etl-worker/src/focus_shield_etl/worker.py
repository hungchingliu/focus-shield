from __future__ import annotations

import signal
import threading
import time
from types import FrameType
from typing import Any

import boto3
import structlog
from prometheus_client import start_http_server

from focus_shield.contracts import parse_s3_event_notification
from focus_shield_etl.clickhouse_sink import ClickHouseSink
from focus_shield_etl.config import EtlWorkerSettings
from focus_shield_etl.logging import configure_logging
from focus_shield_etl.metrics import (
    ETL_DLQ_TOTAL,
    SQS_DLQ_MESSAGES,
    SQS_QUEUE_MESSAGES,
)
from focus_shield_etl.processor import BatchProcessor


def extract_source_from_sqs_body(raw_body: str) -> str:
    """Extract logical source name from an SQS S3 notification body, or 'unknown'."""
    try:
        refs = parse_s3_event_notification(raw_body)
    except Exception:
        return "unknown"
    return refs[0].source if refs else "unknown"


def refresh_queue_depth_metrics(
    *,
    sqs_client: Any,
    queue_name: str,
    queue_url: str,
    dlq_name: str,
    dlq_url: str,
    logger: structlog.stdlib.BoundLogger,
) -> tuple[int, int]:
    """Query SQS ApproximateNumberOfMessages for main queue & DLQ and update Gauges."""
    try:
        main_attrs = sqs_client.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=["ApproximateNumberOfMessages"],
        ).get("Attributes", {})
        dlq_attrs = sqs_client.get_queue_attributes(
            QueueUrl=dlq_url,
            AttributeNames=["ApproximateNumberOfMessages"],
        ).get("Attributes", {})
        main_depth = int(main_attrs.get("ApproximateNumberOfMessages", "0"))
        dlq_depth = int(dlq_attrs.get("ApproximateNumberOfMessages", "0"))
        SQS_QUEUE_MESSAGES.labels(queue_name=queue_name).set(main_depth)
        SQS_DLQ_MESSAGES.labels(queue_name=dlq_name).set(dlq_depth)
        return main_depth, dlq_depth
    except Exception as exc:
        logger.warning("sqs_depth_poll_failed", error=str(exc))
        return 0, 0


def _wait_for_clickhouse(
    settings: EtlWorkerSettings,
    logger: structlog.stdlib.BoundLogger,
    stop_event: threading.Event,
) -> ClickHouseSink:
    while not stop_event.is_set():
        try:
            sink = ClickHouseSink(settings)
            sink.ping()
            logger.info(
                "clickhouse_connected",
                host=settings.clickhouse_host,
                port=settings.clickhouse_port,
                database=settings.clickhouse_database,
            )
            return sink
        except Exception as exc:
            logger.warning("clickhouse_waiting", error=str(exc))
            stop_event.wait(2.0)
    raise RuntimeError("Worker stopped before ClickHouse became ready")


def _wait_for_queue_url(
    sqs_client: Any,
    queue_name: str,
    logger: structlog.stdlib.BoundLogger,
    stop_event: threading.Event,
) -> str:
    while not stop_event.is_set():
        try:
            resp = sqs_client.get_queue_url(QueueName=queue_name)
            queue_url: str = resp["QueueUrl"]
            logger.info("sqs_queue_resolved", queue_name=queue_name, queue_url=queue_url)
            return queue_url
        except Exception as exc:
            logger.warning("sqs_queue_waiting", queue_name=queue_name, error=str(exc))
            stop_event.wait(2.0)
    raise RuntimeError("Worker stopped before SQS queue became ready")


def run_worker(settings: EtlWorkerSettings | None = None) -> int:
    cfg = settings or EtlWorkerSettings()
    logger = configure_logging()
    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: FrameType | None) -> None:
        logger.info("shutdown_signal_received", signum=signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    start_http_server(cfg.etl_metrics_port)
    logger.info("metrics_server_started", port=cfg.etl_metrics_port)

    s3_client = boto3.client(
        "s3",
        region_name=cfg.aws_region,
        endpoint_url=cfg.aws_endpoint_url,
        aws_access_key_id=cfg.aws_access_key_id,
        aws_secret_access_key=cfg.aws_secret_access_key,
    )
    sqs_client = boto3.client(
        "sqs",
        region_name=cfg.aws_region,
        endpoint_url=cfg.aws_endpoint_url,
        aws_access_key_id=cfg.aws_access_key_id,
        aws_secret_access_key=cfg.aws_secret_access_key,
    )

    sink = _wait_for_clickhouse(cfg, logger, stop_event)
    queue_url = _wait_for_queue_url(sqs_client, cfg.sqs_queue_name, logger, stop_event)
    dlq_url = _wait_for_queue_url(sqs_client, cfg.sqs_dlq_name, logger, stop_event)
    processor = BatchProcessor(
        s3_client=s3_client,
        sink=sink,
        logger=logger,
        batch_insert_size=cfg.etl_batch_insert_size,
    )

    last_depth_poll = 0.0
    logger.info("worker_polling_started", queue_name=cfg.sqs_queue_name)
    while not stop_event.is_set():
        now = time.monotonic()
        if now - last_depth_poll >= cfg.etl_queue_metrics_interval_seconds:
            refresh_queue_depth_metrics(
                sqs_client=sqs_client,
                queue_name=cfg.sqs_queue_name,
                queue_url=queue_url,
                dlq_name=cfg.sqs_dlq_name,
                dlq_url=dlq_url,
                logger=logger,
            )
            last_depth_poll = now

        try:
            response = sqs_client.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=10,
                WaitTimeSeconds=cfg.etl_poll_wait_seconds,
                AttributeNames=["ApproximateReceiveCount"],
            )
        except Exception as exc:
            logger.error("sqs_poll_failed", error=str(exc))
            time.sleep(2.0)
            continue

        messages = response.get("Messages", [])
        for msg in messages:
            if stop_event.is_set():
                break
            receipt_handle = msg["ReceiptHandle"]
            body = msg["Body"]
            receive_count = int(msg.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
            try:
                processor.process_sqs_message(body)
                sqs_client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
            except Exception as exc:
                source = extract_source_from_sqs_body(body)
                if receive_count >= cfg.sqs_max_receive_count:
                    ETL_DLQ_TOTAL.labels(source=source, reason=type(exc).__name__).inc()
                logger.error(
                    "sqs_message_unacknowledged",
                    source=source,
                    receive_count=receive_count,
                    error=str(exc),
                )

    logger.info("worker_stopped")
    return 0


def main() -> int:
    return run_worker()


if __name__ == "__main__":
    raise SystemExit(main())
