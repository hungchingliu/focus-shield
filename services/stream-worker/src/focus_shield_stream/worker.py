from __future__ import annotations

import asyncio
import contextlib
import json
import signal
from typing import Any

import boto3
import structlog
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from prometheus_client import start_http_server
from pydantic import ValidationError

from focus_shield.contracts import parse_raw_record_json
from focus_shield_stream.alert_engine import AlertEngineConfig, SlidingWindowAlertEngine
from focus_shield_stream.config import StreamWorkerSettings
from focus_shield_stream.logging import configure_logging
from focus_shield_stream.metrics import (
    STREAM_ALERTS_FIRED_TOTAL,
    STREAM_CONSUMER_LAG,
    STREAM_DLQ_TOTAL,
    STREAM_EVENTS_CONSUMED_TOTAL,
)
from focus_shield_stream.postgres_sink import PostgresAlertSink
from focus_shield_stream.s3_archiver import S3ColdArchiver


async def ensure_kafka_topics(
    settings: StreamWorkerSettings,
    logger: structlog.stdlib.BoundLogger,
    stop_event: asyncio.Event,
) -> None:
    """Wait for Redpanda/Kafka readiness and create required FocusShield topics."""
    topics = [
        NewTopic(
            name=settings.kafka_events_topic,
            num_partitions=settings.kafka_events_partitions,
            replication_factor=1,
        ),
        NewTopic(
            name=settings.kafka_events_dlq_topic,
            num_partitions=1,
            replication_factor=1,
        ),
        NewTopic(
            name=settings.kafka_alerts_topic,
            num_partitions=1,
            replication_factor=1,
        ),
    ]
    while not stop_event.is_set():
        admin = AIOKafkaAdminClient(bootstrap_servers=settings.kafka_bootstrap_servers)
        try:
            await admin.start()
            existing = set(await admin.list_topics())
            missing = [t for t in topics if t.name not in existing]
            if missing:
                with contextlib.suppress(TopicAlreadyExistsError):
                    await admin.create_topics(new_topics=missing, validate_only=False)
            logger.info(
                "kafka_topics_ready",
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topics=[t.name for t in topics],
            )
            return
        except Exception as exc:
            logger.warning(
                "kafka_waiting",
                bootstrap_servers=settings.kafka_bootstrap_servers,
                error=str(exc),
            )
            await asyncio.sleep(2.0)
        finally:
            with contextlib.suppress(Exception):
                await admin.close()


async def _wait_for_postgres(
    settings: StreamWorkerSettings,
    logger: structlog.stdlib.BoundLogger,
    stop_event: asyncio.Event,
) -> PostgresAlertSink:
    sink = PostgresAlertSink(settings, logger=logger)
    while not stop_event.is_set():
        try:
            sink.ensure_schema()
            logger.info(
                "postgres_alerts_schema_ready",
                host=settings.postgres_host,
                port=settings.postgres_port,
            )
            return sink
        except Exception as exc:
            logger.warning("postgres_waiting", error=str(exc))
            sink.close()
            await asyncio.sleep(2.0)
    raise RuntimeError("Stream worker stopped before PostgreSQL became ready")


async def _update_consumer_lag(
    consumer: AIOKafkaConsumer,
    *,
    group_name: str,
    topic_name: str,
) -> None:
    partitions = consumer.assignment()
    if not partitions:
        return
    try:
        end_offsets = await consumer.end_offsets(partitions)
        for tp, end_off in end_offsets.items():
            pos = await consumer.position(tp)
            lag = max(0, int(end_off) - int(pos))
            STREAM_CONSUMER_LAG.labels(
                group=group_name,
                topic=topic_name,
                partition=str(tp.partition),
            ).set(lag)
    except Exception:
        pass


async def _send_dlq(
    producer: AIOKafkaProducer,
    *,
    dlq_topic: str,
    group_name: str,
    reason: str,
    raw_value: bytes | None,
    partition: int,
    offset: int,
) -> None:
    envelope = {
        "group": group_name,
        "reason": reason,
        "partition": partition,
        "offset": offset,
        "raw_payload": (raw_value or b"").decode("utf-8", errors="replace")[:4096],
    }
    await producer.send_and_wait(dlq_topic, json.dumps(envelope).encode("utf-8"))
    STREAM_DLQ_TOTAL.labels(group=group_name, reason=reason).inc()


async def _run_alert_engine_loop(
    settings: StreamWorkerSettings,
    sink: PostgresAlertSink,
    producer: AIOKafkaProducer,
    logger: structlog.stdlib.BoundLogger,
    stop_event: asyncio.Event,
) -> None:
    engine = SlidingWindowAlertEngine(
        AlertEngineConfig(
            doomscrolling_window_sec=settings.doomscrolling_window_sec,
            doomscrolling_threshold_sec=settings.doomscrolling_threshold_sec,
            doomscrolling_critical_sec=settings.doomscrolling_critical_sec,
            ping_burst_window_sec=settings.ping_burst_window_sec,
            ping_burst_threshold=settings.ping_burst_threshold,
            ping_burst_critical=settings.ping_burst_critical,
            late_night_start_hour_utc=settings.late_night_start_hour_utc,
            late_night_end_hour_utc=settings.late_night_end_hour_utc,
            timezone_name=settings.alert_timezone,
            cooldown_sec=settings.alert_cooldown_sec,
        )
    )
    consumer = AIOKafkaConsumer(
        settings.kafka_events_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=settings.alert_consumer_group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    logger.info(
        "alert_engine_consumer_started",
        group=settings.alert_consumer_group,
        topic=settings.kafka_events_topic,
    )
    try:
        while not stop_event.is_set():
            batches: dict[Any, list[Any]] = await consumer.getmany(timeout_ms=1000, max_records=100)
            processed_any = False
            for records in batches.values():
                for rec in records:
                    processed_any = True
                    raw_bytes: bytes | None = rec.value
                    try:
                        raw_text = (raw_bytes or b"").decode("utf-8")
                        event = parse_raw_record_json(raw_text)
                    except (UnicodeDecodeError, ValidationError, ValueError) as exc:
                        STREAM_EVENTS_CONSUMED_TOTAL.labels(
                            group=settings.alert_consumer_group,
                            source="unknown",
                            status="dlq",
                        ).inc()
                        logger.warning(
                            "stream_record_malformed_dlq",
                            group=settings.alert_consumer_group,
                            partition=rec.partition,
                            offset=rec.offset,
                            error=str(exc),
                        )
                        await _send_dlq(
                            producer,
                            dlq_topic=settings.kafka_events_dlq_topic,
                            group_name=settings.alert_consumer_group,
                            reason="schema_validation",
                            raw_value=raw_bytes,
                            partition=rec.partition,
                            offset=rec.offset,
                        )
                        continue

                    STREAM_EVENTS_CONSUMED_TOTAL.labels(
                        group=settings.alert_consumer_group,
                        source=event.source,
                        status="ok",
                    ).inc()

                    alerts = engine.evaluate(event)
                    for alert in alerts:
                        sink.persist_alert(alert)
                        await producer.send_and_wait(
                            settings.kafka_alerts_topic,
                            key=alert.device_id.encode("utf-8"),
                            value=alert.model_dump_json().encode("utf-8"),
                        )
                        STREAM_ALERTS_FIRED_TOTAL.labels(
                            rule_id=alert.rule_id.value,
                            severity=alert.severity.value,
                        ).inc()
                        logger.info(
                            "stream_alert_fired",
                            alert_id=str(alert.alert_id),
                            rule_id=alert.rule_id.value,
                            severity=alert.severity.value,
                            device_id=alert.device_id,
                            source=alert.source,
                        )

            if processed_any:
                await consumer.commit()
            await _update_consumer_lag(
                consumer,
                group_name=settings.alert_consumer_group,
                topic_name=settings.kafka_events_topic,
            )
    finally:
        await consumer.stop()


async def _run_s3_archiver_loop(
    settings: StreamWorkerSettings,
    logger: structlog.stdlib.BoundLogger,
    stop_event: asyncio.Event,
) -> None:
    s3_client = boto3.client("s3", **settings.boto3_client_kwargs())
    archiver = S3ColdArchiver(
        s3_client=s3_client,
        bucket=settings.s3_bucket,
        max_batch_events=settings.s3_flush_max_events,
        flush_interval_sec=settings.s3_flush_interval_sec,
        logger=logger,
    )
    consumer = AIOKafkaConsumer(
        settings.kafka_events_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=settings.archiver_consumer_group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    logger.info(
        "s3_archiver_consumer_started",
        group=settings.archiver_consumer_group,
        topic=settings.kafka_events_topic,
        bucket=settings.s3_bucket,
    )
    try:
        while not stop_event.is_set():
            batches: dict[Any, list[Any]] = await consumer.getmany(timeout_ms=1000, max_records=100)
            for records in batches.values():
                for rec in records:
                    try:
                        raw_text = (rec.value or b"").decode("utf-8")
                        event = parse_raw_record_json(raw_text)
                    except (UnicodeDecodeError, ValidationError, ValueError):
                        STREAM_EVENTS_CONSUMED_TOTAL.labels(
                            group=settings.archiver_consumer_group,
                            source="unknown",
                            status="skipped",
                        ).inc()
                        continue

                    STREAM_EVENTS_CONSUMED_TOTAL.labels(
                        group=settings.archiver_consumer_group,
                        source=event.source,
                        status="ok",
                    ).inc()
                    archiver.add_line(
                        source=event.source,
                        event_date=event.started_at.date(),
                        raw_json_line=raw_text,
                    )

            if archiver.should_flush():
                try:
                    archiver.flush()
                    await consumer.commit()
                except Exception as exc:
                    logger.warning("s3_archiver_flush_retrying", error=str(exc))

            await _update_consumer_lag(
                consumer,
                group_name=settings.archiver_consumer_group,
                topic_name=settings.kafka_events_topic,
            )

        # Graceful shutdown flush
        if archiver.buffered_count > 0:
            try:
                archiver.flush()
                await consumer.commit()
            except Exception as exc:
                logger.warning("s3_archiver_shutdown_flush_failed", error=str(exc))
    finally:
        await consumer.stop()


async def run_stream_worker_async(settings: StreamWorkerSettings | None = None) -> int:
    cfg = settings or StreamWorkerSettings()
    logger = configure_logging(cfg.service_name)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    start_http_server(cfg.stream_metrics_port)
    logger.info("stream_metrics_server_started", port=cfg.stream_metrics_port)

    await ensure_kafka_topics(cfg, logger, stop_event)
    if stop_event.is_set():
        return 0

    sink = await _wait_for_postgres(cfg, logger, stop_event)
    producer = AIOKafkaProducer(bootstrap_servers=cfg.kafka_bootstrap_servers)
    await producer.start()

    tasks = [
        asyncio.create_task(_run_alert_engine_loop(cfg, sink, producer, logger, stop_event)),
    ]
    if cfg.enable_s3_archiver:
        tasks.append(asyncio.create_task(_run_s3_archiver_loop(cfg, logger, stop_event)))

    try:
        await asyncio.gather(*tasks)
    finally:
        await producer.stop()
        sink.close()
        logger.info("stream_worker_stopped")

    return 0


def main() -> int:
    return asyncio.run(run_stream_worker_async())


if __name__ == "__main__":
    raise SystemExit(main())
