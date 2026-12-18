# ADR-0005: Kappa-Lite Hot + Cold Streaming Architecture with Redpanda & Modular `API_MODE`

- **Status**: Accepted
- **Date**: 2026-12-18
- **Milestone**: M7

## Context
FocusShield's M1–M6 architecture implemented a durable, auditable **Cold Path** (`S3 (.jsonl.gz) -> SQS -> ETL Worker -> ClickHouse -> Airflow -> PostgreSQL`). While ideal for 7–30+ day trend analytics and exact daily reconciliation, file-drop batching cannot react in under a second to live behavioral events (such as a 20-minute doomscrolling streak or a rapid chat-ping burst).

We needed a **Hot Streaming Path** that:
1. Delivers sub-second behavioral alerts to the React UI without reloading.
2. Uses standard Kafka wire protocol (`aiokafka`, partitioned topics keyed by `device_id`, consumer groups, manual offset commits, and consumer lag observability).
3. Fits inside the existing single-node `m7i-flex.large` (`2 vCPU`, `8 GiB` RAM, AWS Free Plan) budget without managed MSK/Kinesis costs.
4. Keeps the **App Plane (`:80`) strictly read-only** while staying ready for real external collectors in M8.

## Decision
1. **Redpanda (Single-Node Kafka-Compatible Broker)** over JVM Kafka or Redis Streams:
   - Redpanda provides 100% Kafka API compatibility without ZooKeeper or JVM overhead, running capped at `--overprovisioned --smp=1 --memory=512M` (`1Gi` K8s limit) alongside Airflow (`2048Mi` limit on AWS demo) and ClickHouse (`2Gi` limit).
   - **Redis Streams vs. Kafka Trade-off**: Redis Streams uses less RAM (~40 MiB) and works well below ~50k events/sec, but hits single-core CPU ceilings, memory-bound outage backpressure, and lack of native per-key partitioned consumer ordering at 100k+ events/sec. Choosing Redpanda provides authentic Kafka semantics (`focus_shield.events` with 3 partitions keyed by `device_id`, `focus_shield.events.dlq`, `focus_shield.alerts`).
2. **Kappa-Lite Fan-Out (`services/stream-worker`)**:
   - **Consumer Group A (`focus-shield-alert-engine`)**: Evaluates stateful per-device sliding-window rules (`doomscrolling_streak`, `ping_burst`, `late_night_guard`) with 15-min cooldown deduplication, writes idempotently (`ON CONFLICT (alert_id) DO NOTHING`) to PostgreSQL `focus_alerts`, publishes to `focus_shield.alerts` for SSE fan-out, and routes malformed records to `focus_shield.events.dlq`.
   - **Consumer Group B (`focus-shield-s3-archiver`)**: Buffers valid live stream events and flushes gzipped `.jsonl.gz` files to S3 every 30s or 50 events (committing offsets only after `s3.put_object` succeeds), automatically bridging live events into the existing M1–M6 Cold Path with zero dual-write drift.
   - Bulk historical backfills (`focus-shield-generate --days 30`) continue writing directly to S3, bypassing real-time alerting.
3. **Strict Read-Only App Plane + Modular `API_MODE=query|ingest|all`**:
   - App Plane Nginx (`:80`) explicitly blocks `POST /v1/ingest/*` with HTTP `403` and proxies unbuffered Server-Sent Events (`GET /v1/stream/alerts`, `X-Accel-Buffering: no`) alongside read-only `GET /v1/alerts`.
   - `services/api` isolates `POST /v1/ingest/events` (authenticated via `X-API-Key`) in `ingest.py` with zero database dependencies and supports `API_MODE=query|ingest|all`. The single-node demo defaults to `API_MODE=all` (avoiding extra CI build/maintenance cost) while enabling a 1-line Helm split into credential-isolated `query` and `ingest` Deployments for M8 external tunnels (Cloudflare Tunnel / Tailscale).

## Consequences
- **Positive**: Authentic Kafka streaming experience (partitions, consumer groups, lag metrics, DLQ), sub-second live UI alerts via SSE, unified Cold Path reconciliation via S3 archiver, and zero additional AWS cloud cost.
- **Negative / Trade-offs**: Adds ~650–800 MiB RAM usage on `m7i-flex.large` (`redpanda` + `stream-worker`); sliding-window state inside `alert-engine` is in-memory (rebuilds naturally on restart; durable deduplication is enforced by deterministic UUIDv5 `alert_id` in PostgreSQL).
