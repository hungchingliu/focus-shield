# Milestone M7 Plan — Kappa-Lite Hot + Cold Streaming Pipeline (Redpanda / Kafka)

## Goal
Add a sub-second **Hot Streaming Path** powered by **Redpanda** (single-node Kafka-compatible broker) alongside FocusShield's existing M1–M6 Cold Path — implementing a **Kappa-Lite** architecture with real-time stateful distraction/burst alerting, live Server-Sent Events (`SSE`) in the React UI, Kafka consumer lag observability in Grafana, and strict **read-only App Plane** isolation.

---

## Architecture Overview

```text
CLI Simulator (or future M8 Collectors)
  │  POST /v1/ingest/events (X-API-Key) — Private Ops/Internal Plane ONLY (:30088 / cluster)
  ▼
FastAPI Ingest Gateway ──► Redpanda (Kafka Protocol)
                             Topic: focus_shield.events (3 partitions, key=device_id)
                                │                                   │
         Consumer Group A       │ (Hot Path: < 1s)                  │ Consumer Group B (Cold Bridge: 30s / 50 events)
     focus-shield-alert-engine  ▼                                   ▼ focus-shield-s3-archiver
                     Stateful Window Alert Engine            Micro-Batch S3 Flusher (.jsonl.gz)
                     (doomscrolling / ping_burst /                  │
                      late_night + 15m cooldown)                    ▼
                        │                    │              Existing M1–M6 Cold Path
                        ▼                    ▼              (S3 → SQS → ETL → ClickHouse
                 Postgres `focus_alerts`  Topic:             → Airflow → Postgres summaries)
                 (idempotent upsert)      focus_shield.alerts
                        │                    │
                        └────────┬───────────┘
                                 ▼
              FastAPI Read-Only Endpoints (App Plane :80)
              • GET /v1/alerts           (historical alert feed)
              • GET /v1/stream/alerts    (SSE live push, < 500ms)
              • POST /v1/ingest/*        (explicitly HTTP 403 on App Plane Nginx!)
                                 │
                                 ▼
                  React Web UI `LiveAlertsPanel`
```

---

## Scope & Proposed Changes

### 1. Shared Contracts (`libs/contracts/`)
- Add **`libs/contracts/focus_shield/contracts/streaming.py`** (exported from `__init__.py`, keeping `libs/contracts/` dependency-light):
  - `AlertSeverity` (`info`, `warning`, `critical`)
  - `AlertRuleId` (`doomscrolling_streak`, `ping_burst`, `late_night_guard`)
  - `FocusAlertEvent` (deterministic `alert_id`, `rule_id`, `severity`, `device_id`, `device_name`, `source`, `title`, `message`, `window_sec`, `observed_value`, `threshold_value`, `triggered_at`, `metadata`)
  - `StreamIngestRequest` (`events: list[dict[str, Any]]`, `1 <= len <= 500`) & `StreamIngestResponse` (`accepted`, `topic`, `partitions`)
  - `AlertListResponse` (paginated/filtered response for `GET /v1/alerts`)

### 2. New Service: `services/stream-worker/` (`focus_shield_stream`)
- New `uv` workspace member with `aiokafka`, `boto3`, `psycopg2-binary`, `prometheus-client`, `pydantic-settings`, `structlog`, and multi-arch `Dockerfile`.
- **Consumer Group A — Stateful Alert Engine (`alert_engine.py`)**:
  - Evaluates 3 real-time rules per `device_id`:
    1. **`doomscrolling_streak`** (`warning`/`critical`): `>= 1200s` (20 min) of `Social`/`Entertainment` within a rolling **30-min** window (`>= 2400s` escalates to `critical`).
    2. **`ping_burst`** (`warning`/`critical`, Threat-DataHub brute-force analogue): `>= 10` rapid pings or session switches within a rolling **5-min** window.
    3. **`late_night_guard`** (`info`/`warning`): `Social`/`Entertainment` session during quiet hours (`23:00–05:59 UTC`).
  - Per-`(device_id, rule_id)` cooldown (default `900s`) + deterministic UUIDv5 `alert_id` for idempotent Postgres inserts (`ON CONFLICT (alert_id) DO NOTHING`).
  - Persists alerts to PostgreSQL `focus_alerts` (runs idempotent `CREATE TABLE IF NOT EXISTS focus_alerts` on startup) AND publishes fired alerts to `focus_shield.alerts` for SSE fan-out.
  - Routes malformed payloads to `focus_shield.events.dlq` and commits offsets manually after side effects succeed (at-least-once).
- **Consumer Group B — Kappa-Lite S3 Cold Archiver (`s3_archiver.py`)**:
  - Buffers valid events per `(source, event_date)` and flushes gzipped `.jsonl.gz` batches to S3 (`raw/<source>/dt=YYYY-MM-DD/stream-<ts>-<id>.jsonl.gz`) every `30s` or `50` events, committing Kafka offsets **only after `s3.put_object` succeeds**.
- **Prometheus Metrics (`:9102/metrics`)**:
  - `focus_shield_stream_events_consumed_total{group,source,status}`
  - `focus_shield_stream_alerts_fired_total{rule_id,severity}`
  - `focus_shield_stream_dlq_total{group,reason}`
  - `focus_shield_stream_consumer_lag{group,topic,partition}`
  - `focus_shield_stream_s3_flushes_total{status}`

### 3. FastAPI Gateway & Modular `API_MODE` (`services/api/` + Nginx)
- **Modular Plane Separation (`API_MODE=query|ingest|all`, default `all`)**:
  - Isolate `POST /v1/ingest/events` + `KafkaEventProducer` inside `services/api/src/focus_shield_api/ingest.py` with **zero imports or dependencies** on Postgres/ClickHouse repositories.
  - `all` *(default single-pod mode for local Compose & AWS `k3s` demo)*: mounts both read-only query/SSE routes and private `POST /v1/ingest/events`.
  - `query`: mounts **only** read-only `GET /v1/*` + `GET /v1/stream/alerts`.
  - `ingest`: mounts **only** `POST /v1/ingest/events` + `/health`/`/ready` (never opens Postgres/ClickHouse pools — ready for a 1-line Helm split in M8).
- **Read-Only Alert & SSE Endpoints**: `GET /v1/alerts`, `GET /v1/stream/alerts` (`text/event-stream`).
- **Strict Read-Only App Plane Nginx Rules** (`services/web-ui/nginx.conf` & `infra/helm/focus-shield/templates/configmaps.yaml`):
  - `location ^~ /v1/ingest { return 403; }`
  - `location = /v1/stream/alerts` with `proxy_buffering off; proxy_cache off; proxy_http_version 1.1; proxy_set_header Connection ""; proxy_read_timeout 3600s;`.

### 4. Live Stream Simulator CLI (`services/generator/`)
- Add `focus-shield-stream-sim` CLI entrypoint (`stream_sim.py`) with scenarios `doomscrolling`, `ping_burst`, `late_night`, `poison_pill`, `all` targeting private API (`--target api`) or direct Redpanda (`--target kafka`).

### 5. React Web UI (`services/web-ui/`) — Strictly Read-Only
- Add **`LiveAlertsPanel`** component fetching `GET /v1/alerts?limit=10` and subscribing to `EventSource("/v1/stream/alerts")` for sub-second updates.

### 6. Infrastructure, Observability, CI/CD & Docs
- Add `redpanda` + `stream-worker` to `infra/local/docker-compose.yml` and Helm chart (`redpanda.yaml`, `stream-worker.yaml`), tune Airflow AWS demo limit to `2048Mi`, sync Prometheus/Grafana streaming panels & alert rules, add `stream-worker` to `.github/workflows/ci.yml` Docker build matrix, add `make stream-demo`, and author `docs/adr/0005-kappa-lite-redpanda-streaming.md`.
