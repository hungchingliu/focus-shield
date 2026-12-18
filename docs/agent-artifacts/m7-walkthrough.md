# M7 Walkthrough — Kappa-Lite Hot + Cold Streaming Pipeline (Redpanda / Kafka)

> Archived verified Antigravity walkthrough artifact (machine-local paths normalized to repository-relative paths).

## What Was Built

Milestone 7 added a sub-second **Hot Streaming Path** powered by **Redpanda** (Kafka-compatible C++ broker) alongside FocusShield's M1–M6 Cold Path — implementing a **Kappa-Lite** architecture with stateful real-time alerting, live Server-Sent Events (`SSE`) in a strictly read-only React App Plane, modular `API_MODE=query|ingest|all` separation, and Kafka consumer lag observability:

1. **Shared Streaming Contracts (`libs/contracts/`)**
   - `streaming.py`: Added `AlertSeverity`, `AlertRuleId`, `FocusAlertEvent`, `build_deterministic_alert_id` (UUIDv5), `StreamIngestRequest`, `StreamIngestResponse`, and `AlertListResponse`.

2. **Kappa-Lite Stream Worker (`services/stream-worker/`)**
   - `alert_engine.py`: Stateful per-`device_id` sliding-window detector (`doomscrolling_streak`, `ping_burst`, `late_night_guard`) with 15-minute cooldown deduplication and critical severity escalation.
   - `postgres_sink.py`: Idempotent `CREATE TABLE IF NOT EXISTS focus_alerts` schema ensure + `ON CONFLICT (alert_id) DO NOTHING` persistence.
   - `s3_archiver.py`: Independent Consumer Group B (`focus-shield-s3-archiver`) micro-batch flusher writing gzipped `.jsonl.gz` files into S3 every `30s` / `50` events, preserving unuploaded buffers on failure so Kafka offsets never commit ahead of S3.
   - `worker.py` & `metrics.py`: Topic auto-bootstrap (`focus_shield.events` 3 partitions keyed by `device_id`, `focus_shield.events.dlq`, `focus_shield.alerts`), manual offset commits, Kafka DLQ routing, and Prometheus metrics on `:9102/metrics`.

3. **FastAPI Modular `API_MODE`, Live SSE & Read-Only App Plane (`services/api/`, `services/web-ui/`)**
   - `ingest.py` & `config.py`: Isolated `POST /v1/ingest/events` (`X-API-Key` auth, zero DB dependencies) gated by `API_MODE=query|ingest|all` (default `all` for single-node demo; 1-line Helm split ready for M8).
   - `alert_stream.py` & `app.py`: Added read-only `GET /v1/alerts` and unbuffered SSE `GET /v1/stream/alerts` (`text/event-stream`).
   - `nginx.conf` & Helm `configmaps.yaml`: Enforced `location ^~ /v1/ingest { return 403; }` on App Plane `:80` and unbuffered SSE proxying (`X-Accel-Buffering: no`, `proxy_buffering off`).
   - `LiveAlertsPanel.tsx`: Strictly read-only React alerts panel loading historical alerts and subscribing to live `EventSource("/v1/stream/alerts")` frames.
   - `stream_sim.py` (`focus-shield-stream-sim`, `make stream-demo`): Multi-scenario burst simulator (`doomscrolling`, `ping_burst`, `late_night`, `poison_pill`, `all`) over private API or direct Kafka.

4. **Redpanda Infra, Hardening, Observability & Executable E2E Gate**
   - Added `redpanda` (`v24.2.12`, `--overprovisioned --smp=1 --memory=384M` on `k3s`) and `stream-worker` to Docker Compose, Helm (`redpanda.yaml`, `stream-worker.yaml`), and `.github/workflows/ci.yml`.
   - Hardened `k3s` Redpanda deployment after live AWS debugging: added `fix-data-permissions` `initContainer` (`chown -R 101:101`) for `local-path` PVC, switched readiness/liveness probes to `rpk cluster health`, fixed Kubernetes `args:` vs. `command:` so Redpanda runs via `/entrypoint.sh`, and updated `deploy-aws.yml` to clear `CrashLoopBackOff` StatefulSet pods and dump pod diagnostics on failure.
   - Synced Hot Path Grafana panels & Prometheus alert rules (`FocusShieldStreamDlqNonEmpty`, `FocusShieldStreamConsumerLagHigh`), authored `docs/adr/0005-kappa-lite-redpanda-streaming.md`, and added `scripts/verify_m7_streaming.sh` (`make verify-m7`).

---

## Validation Results

| Verification Gate | Command | Result |
| :--- | :--- | :--- |
| Python Lint & Strict Types | `.venv/bin/ruff check . && .venv/bin/mypy libs services` | **PASS** (`All checks passed!`, 53 source files) |
| Python Unit Tests | `.venv/bin/pytest` | **PASS** (`58 passed in 0.63s`) |
| React Web UI Lint & Build | `npm --prefix services/web-ui run lint && build` | **PASS** (0 lint errors; Vite build in `1.90s`) |
| Terraform + Helm + CI IaC | `scripts/verify_m4_iac.sh` | **PASS** (30 rendered K8s manifests including Redpanda & `stream-worker`; Grafana/Prometheus 0 diff) |
| **Live Hot + Cold E2E Smoke** | **`scripts/verify_m7_streaming.sh`** (`make verify-m7`) | **PASS** (`403` App Plane, `401` bad key, `3` live SSE alerts, Postgres persistence, Kafka DLQ `0->1`, S3 Cold Archiver flush `0->1` → `16` ClickHouse `stream-*` rows, Prometheus UP) |

### Live E2E Output (`scripts/verify_m7_streaming.sh`)
```text
[verify-m7] 1/6 Checking Hot Path service health (MODE=local)...
[verify-m7] Core services are healthy.
[verify-m7] 2/6 Verifying read-only App Plane (403 on Nginx /v1/ingest) and X-API-Key auth (401)...
[verify-m7] Verified App Plane read-only enforcement (HTTP 403) & ingest auth (HTTP 401).
[verify-m7] 3/6 Firing live Hot Path burst (16 events) and verifying SSE push + Postgres focus_alerts...
[verify-m7] Verified persisted Postgres focus_alerts covering all 3 rules (3 total).
[verify-m7] Verified live SSE delivery (3 live alert frame(s) received over App Plane).
[verify-m7] 4/6 Verifying Kafka DLQ isolation (poison_pill -> focus_shield.events.dlq)...
[verify-m7] Verified Kafka DLQ isolation (focus_shield_stream_dlq_total: 0->1).
[verify-m7] 5/6 Verifying Kappa-Lite S3 Cold Archiver flush -> SQS -> ETL -> ClickHouse...
[verify-m7] Verified Kappa-Lite bridge (S3 flushes: 0->1, ClickHouse stream-* rows: 16).
[verify-m7] 6/6 Verifying Prometheus scrape target and Hot Path metrics...
[verify-m7] Prometheus focus-shield-stream-worker target UP and all Hot Path metrics live.
[verify-m7] PASS: M7 Redpanda Kappa-Lite streaming, SSE, DLQ, S3 bridge, and Prometheus verification succeeded!
```
