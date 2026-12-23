# FocusShield — 10-Minute Interview Demo & System Design Guide

Use this guide when walking through **FocusShield** live in a backend, data-platform, or cloud-architecture interview.

---

## Part 1: 10-Minute Live Demo Script

### Before the Call (2 minutes)
Choose **Local Docker Compose (`$0`)** or **Live AWS `k3s` via Zero-Ingress SSM**:

```bash
# Local option:
make up
make seed-backfill   # Seeds 30 days of realistic 5-source data + triggers Airflow auto_discover

# OR AWS live option (after GitHub Actions `action: up` with seed_days=30):
# Terminal 1 (App Plane — strictly read-only :80 -> localhost:8080):
AWS_PROFILE=focus-shield make aws-tunnel
# Terminal 2 (Ops & Dev Plane — Airflow :8081, Grafana :3001, Private API/Swagger :8000):
AWS_PROFILE=focus-shield make aws-tunnel-ops
```

Have 4 browser tabs open (AWS SSM URLs shown; locally UI is `:3000` and Airflow is `:8080`):
1. `http://localhost:8080/` — **App Plane**: React Screen Time Dashboard (read-only)
2. `http://localhost:3001/` — **Ops Plane**: Grafana DataHub Operations Dashboard
3. `http://localhost:8081/` — **Ops Plane**: Apache Airflow `daily_screentime_rollup` DAG
4. `http://localhost:8000/docs` — **Dev/Ops Plane**: FastAPI OpenAPI / Swagger UI

### Minute 0–2: Architecture & Problem Framing
- Open [`README.md`](../README.md) and walk through the **Kappa-Lite Hot + Cold Architecture Diagram** and **App Plane vs. Ops/Dev Plane table**.
- Key framing: *"I rebuilt a production-style multi-source datahub — combining a sub-second Redpanda/Kafka Hot Path for real-time behavioral alerts with an S3 → SQS → ClickHouse → Airflow → PostgreSQL Cold Path for 30-day reconciled analytics — deployed on AWS with zero public inbound ports via SSM Port Forwarding, 2-stage OIDC GitHub Actions CD, and `$0` idle spend after teardown."*

### Minute 2–4: 30-Day Analytics, Hybrid Serving & Read-Only App Plane (`M2`, `M6`)
- Show **React Web UI** (`http://localhost:8080/`):
  - Toggle **7D / 14D / 30D** presets to show realistic weekday (Coding/Productivity) vs. weekend (heavy Social/Entertainment) curves backfilled across all 5 sources.
  - Click a date on the **Daily Trend Chart** and a bar on the **Category Chart** (served fast from indexed **PostgreSQL** rollups), then click an app row to open the **Raw Session Drawer** (bypasses Postgres and queries **ClickHouse `FINAL`** directly).
  - Highlight the **App Plane vs. Ops Plane security boundary**: `POST http://localhost:8080/v1/ingest/events` returns `403 Forbidden` on App Plane Nginx, and Airflow/Grafana/Swagger are never routed on `:80`.

### Minute 4–7: Live Kappa-Lite Streaming Demo (`M7`) & Cold Path Resilience (`M3`)
- Keep React UI (`http://localhost:8080/`) visible next to your terminal and run:
  ```bash
  make stream-demo
  ```
- Point out what happens in **two speeds**:
  1. **Hot Path (`< 1s`)**: Private `POST http://localhost:8000/v1/ingest/events` (`X-API-Key`) → Redpanda `focus_shield.events` (3 partitions, `key=device_id`) → Consumer Group A (`focus-shield-alert-engine`) evaluates sliding windows → writes idempotently to Postgres `focus_alerts` & pushes via **SSE** (`GET /v1/stream/alerts`) → 3 alerts (`doomscrolling_streak`, `ping_burst`, `late_night_guard`) appear live in React without refreshing.
  2. **Cold Bridge (`~30s`)**: Independent Consumer Group B (`focus-shield-s3-archiver`) flushes the streamed events as `.jsonl.gz` into S3 → SQS → `etl-worker` → ClickHouse automatically (zero dual-write drift).
- Switch to **Grafana Ops Dashboard** (`http://localhost:3001/`):
  - Show both Cold Path panels (5 sources, `p95` batch duration, invalid poison-pill isolation, SQS Main vs. DLQ depth) and Hot Path panels (events consumed by both consumer groups, alerts fired by rule, Redpanda consumer lag returning to `0`, stream DLQ, and S3 Cold Archiver flushes).

### Minute 7–10: Cloud Security, Real Edge Collectors & AI Co-Development Workflow (`M4`–`M8`)
- Show [`infra/terraform/compute_k3s.tf`](../infra/terraform/compute_k3s.tf) (zero inbound SG rules by default, `IMDSv2` `hop_limit = 2`, SSM keyless access), [`.github/workflows/deploy-aws.yml`](../.github/workflows/deploy-aws.yml) (2-stage Terraform `plan` → manual approval → `apply` + keyless SSM Helm deploy + SQS drain wait + Airflow `auto_discover` trigger), and [`docs/adr/`](adr/) (`ADR-0001`, `ADR-0002`, `ADR-0005`, `ADR-0006`).
- Briefly highlight [`docs/SPEC.md`](SPEC.md), [`docs/devlog/`](devlog/) (`M0`–`M8`), and [`AGENTS.md`](../AGENTS.md) as proof of disciplined, auditable AI co-development.

---

## Part 2: Deep-Dive System Design Q&A Cheat Sheet

### 1. Why combine a Hot Streaming Path (Redpanda) with a Cold File-Drop Path (S3 → SQS)?
- **Hot Path (Redpanda / Kafka)** answers *"What is happening right now?"* in `< 1s` using stateful per-`device_id` sliding windows (e.g., 20m doomscrolling streak, 5m ping burst).
- **Cold Path (S3 → SQS → ETL → ClickHouse → Airflow → Postgres)** answers *"What happened across 7–30+ days with 100% reconciled accuracy?"* with 5–10× gzip compression, immutable audit replay, and exact daily reconciliation.
- **Kappa-Lite Bridge**: Consumer Group B (`focus-shield-s3-archiver`) flushes live stream batches to S3 every 30s/50 events so streamed data enters the Cold Path without duplicating ETL logic — while 30-day historical backfills drop straight to S3 so old data doesn't fire fake live alerts.

### 2. Why Redpanda (Kafka protocol) instead of Redis Streams — and when do you switch?
- **Redis Streams** (~40 MiB RAM) is great below ~50k events/sec, but runs on a single main CPU thread, holds stream entries in RAM (risking OOM or trimming during consumer outages), and distributes consumer-group items round-robin rather than guaranteeing per-key partition ordering across parallel workers.
- **Kafka / Redpanda** partitions topics by `device_id` (strict per-device ordering + horizontal parallelism), writes sequentially to disk (buffering hours/days of outage safely), and scales linearly across brokers. Redpanda gives 100% Kafka wire compatibility (`aiokafka`) without JVM/ZooKeeper overhead, fitting inside a `384M` cap on our `8 GiB` node (see [`ADR-0005`](adr/0005-kappa-lite-redpanda-streaming.md)).

### 3. Why keep the App Plane strictly read-only, and why `API_MODE=query|ingest|all`?
- **3-Plane Separation**: Human browsers (`App Plane`, read-only `GET` + SSE), machine telemetry writes (`Ingest Plane`, `POST /v1/ingest/events` + `X-API-Key`), and platform operators (`Ops Plane`, Airflow/Grafana/Swagger over isolated NodePorts) have completely different auth, blast-radius, and scaling profiles.
- **Modular Monolith → Clean Split**: Isolating `ingest.py` with zero Postgres/ClickHouse dependencies and gating routes via `API_MODE=query|ingest|all` avoids microservice CI/build sprawl on a single-node demo (`API_MODE=all` + Nginx `403` on `:80`), while allowing a 1-line Helm split into credential-isolated `query` and `ingest` pods when external collectors connect via Cloudflare Tunnel / Tailscale in M8.

### 4. Why Zero-Ingress AWS SSM Port Forwarding instead of a public IP or IP allowlist?
- Opening `:80` with `0.0.0.0/0` exposes unauthenticated demos to automated internet scanners; maintaining a static IP allowlist (`admin_cidr`) constantly breaks on mobile hotspots / CGNAT.
- Defaulting `admin_cidr = ""` creates **zero inbound Security Group rules** and tunnels encrypted traffic over IAM-authenticated `AWS-StartPortForwardingSession` (outbound-only `amazon-ssm-agent`) at `$0` — matching enterprise bastion-free private cluster access.

### 5. Why use both ClickHouse AND PostgreSQL instead of one database?
- **ClickHouse** excels at append-only raw event storage, columnar compression (~150 bytes/row compressed), partition pruning (`toYYYYMM(event_date)`), and deep raw session drill-downs.
- **PostgreSQL** excels at low-latency concurrent point lookups (`daily_*_summary`, `focus_alerts`) and transactional `INSERT ... ON CONFLICT` serving without putting OLAP scan pressure on the ingestion store.

### 6. How do you guarantee zero double-counting under at-least-once delivery?
- **Cold Path**: ClickHouse `ReplacingMergeTree(ingested_at)` keyed by `(event_date, source, device_id, event_id)` + deterministic `uuid5` midnight UTC splitting + Airflow `FINAL` rollups + transactional Postgres `ON CONFLICT DO UPDATE` + `verify_rollup_quality` reconciliation.
- **Hot Path**: Manual Kafka offset commits **after** side effects succeed (Postgres persist / S3 `put_object`), deterministic UUIDv5 `alert_id` with `ON CONFLICT (alert_id) DO NOTHING`, and 15-min per-`(device_id, rule_id)` cooldown deduplication.

### 7. How do you handle poison pills without stalling either pipeline?
- **Cold Path (2 tiers)**: Bad JSON/schema rows inside a `.jsonl.gz` log structured warnings, increment `focus_shield_etl_records_total{status="invalid"}`, and skip so healthy rows succeed; corrupt files omit `sqs.delete_message()`, retry 3×, and redrive to `focus-shield-ingest-dlq`.
- **Hot Path**: Malformed Kafka records route to `focus_shield.events.dlq`, increment `focus_shield_stream_dlq_total`, trigger `FocusShieldStreamDlqNonEmpty`, and commit past the bad offset so healthy events keep flowing.

### 8. Where are the capacity limits on the single-node `m7i-flex.large` (`8 GiB` RAM, `5Gi` ClickHouse PVC)?
- A 30-day realistic demo backfill (~3,750 events) uses `< 15 MB` in ClickHouse and `< 2 MB` in Postgres (< 1% of capacity); a single personal user (~1M events/yr) fits for 10+ years.
- The first real ceilings under multi-tenant growth are: (1) `5Gi` ClickHouse PVC (~15M–20M compressed raw rows), (2) `2Gi` ClickHouse RAM limit on wide multi-month `FINAL` scans (solve via incremental `AggregatingMergeTree` materialized views), and (3) shared `2 vCPU` contention across 10 workloads (>500 events/sec sustained → split to dedicated ClickHouse/RDS/Redpanda nodes).

### 9. Why a Kubernetes `Job`/`CronJob` for the generator instead of an Airflow DAG?
- **Producer/Consumer Decoupling**: In production, devices push telemetry to S3 or Ingest API without knowing Airflow exists. Keeping mock backfills (`Job`) and optional continuous drops (`CronJob`) as standalone K8s workloads preserves that event-driven contract, reserving Airflow for downstream OLAP rollups (`auto_discover` + reconciliation) and future pull-based SaaS connectors (like Google Calendar API).

### 10. How do real macOS & Chrome collectors ship telemetry without opening EC2 ports, leaking privacy, or double-counting? (`M8`, [`ADR-0006`](adr/0006-zero-ingress-edge-collectors.md))
- **Local Endpoint Edge Hub (Zero Cloud Secrets in Chrome)**: The Chrome Manifest V3 extension (`services/browser-ext/`) holds zero AWS/API keys and requests minimal permissions (`tabs`, `idle`, `alarms`, `storage` — no `<all_urls>`, no content scripts). It strips URLs to domain-only, ignores Incognito, persists state in `chrome.storage.session` across MV3's 30s worker sleep, chunks continuous sessions every 60s via `chrome.alarms` (so `doomscrolling_streak` fires live while watching), and posts only to loopback `127.0.0.1:47123` with a per-install Bearer token.
- **Zero-Permission macOS Capture & Browser Deduplication**: `services/collector/` polls foreground app (`NSWorkspace` / `lsappinfo`) and hardware `HIDIdleTime` (`Quartz` / `ioreg`) every 5s with zero Accessibility/Screen Recording prompts, hashes window titles (`sha256`), drops denylisted apps (`1Password`, `Keychain Access`, `loginwindow`), and suppresses generic `"Google Chrome"` macOS intervals while `browser-ext` is active (`dedupe_browser_apps = true`) so Chrome usage is never double-counted.
- **Offline Durability & Zero-Ingress Cloud Ingest**: Every interval lands in a local **SQLite WAL spool** (`~/.focus-shield/spool.db`) and ships via **`HybridTransport`**: live HTTP (`POST /v1/ingest/events` → Redpanda) when reachable, automatic **write-only S3 Cold Path fallback** (`s3:PutObject` scoped strictly to `raw/macos-window/*` & `raw/browser-ext/*`) after `300s` when offline or EC2 is off. On AWS, EC2 keeps **0 inbound SG rules** using SSM for dev/ops or an opt-in outbound `cloudflared` Zero-Trust Tunnel pointing exclusively to an isolated `focus-shield-ingest` pod (`API_MODE=ingest`, zero DB secrets).
