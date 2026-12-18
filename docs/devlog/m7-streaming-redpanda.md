# M7 — Kappa-Lite Hot + Cold Streaming Pipeline (Redpanda / Kafka)

- **Date**: 2026-12-18
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m7-plan.md`, `docs/agent-artifacts/m7-walkthrough.md`

## Goal
Introduce a sub-second **Hot Streaming Path** powered by **Redpanda** (single-node Kafka-compatible broker) implementing a **Kappa-Lite** architecture: stateful real-time behavioral alerting, live Server-Sent Events (`SSE`) in a strictly read-only React App Plane, automatic micro-batch bridging into the M1–M6 S3 Cold Path, and modular `API_MODE=query|ingest|all` separation ready for M8 real collectors.

## What Was Built
- **Shared Contracts (`libs/contracts/`)**:
  - `libs/contracts/focus_shield/contracts/streaming.py`: Added `AlertSeverity`, `AlertRuleId`, `FocusAlertEvent`, `build_deterministic_alert_id`, `StreamIngestRequest`, `StreamIngestResponse`, and `AlertListResponse`.
  - `libs/contracts/tests/test_contracts.py`: Added streaming contract and deterministic UUIDv5 alert ID tests.
- **New Streaming Worker Service (`services/stream-worker/`)**:
  - `alert_engine.py`: Stateful per-`device_id` sliding-window evaluator (`doomscrolling_streak`, `ping_burst`, `late_night_guard`) with 15-minute cooldown deduplication and critical severity escalation.
  - `postgres_sink.py`: Idempotent `CREATE TABLE IF NOT EXISTS focus_alerts` schema bootstrap and `ON CONFLICT (alert_id) DO NOTHING` persistence.
  - `s3_archiver.py`: Kappa-Lite micro-batch flusher buffering raw JSONL lines per `(source, event_date)` and uploading `.jsonl.gz` to S3 every 30s or 50 events while preserving unuploaded buffers on failure so Kafka offsets never commit ahead of S3.
  - `worker.py` & `metrics.py`: Topic bootstrapper (`focus_shield.events` 3 partitions keyed by `device_id`, `focus_shield.events.dlq`, `focus_shield.alerts`), two independent Kafka consumer groups (`focus-shield-alert-engine`, `focus-shield-s3-archiver`), DLQ routing, and Prometheus metrics on `:9102/metrics`.
  - `tests/test_stream_worker.py`: Unit tests for sliding-window rules, cooldowns, Postgres idempotency, and S3 archiver failure safety.
- **FastAPI Gateway & Read-Only App Plane (`services/api/` + Nginx)**:
  - `config.py`, `ingest.py`, `alert_stream.py`, `app.py`, `repositories/postgres.py`, `service.py`: Added `API_MODE=query|ingest|all` (default `all`), `X-API-Key`-protected `POST /v1/ingest/events` (isolated in `ingest.py` with zero DB imports), `GET /v1/alerts`, and `GET /v1/stream/alerts` (`text/event-stream` SSE).
  - `services/web-ui/nginx.conf` & `infra/helm/focus-shield/templates/configmaps.yaml`: Enforced `location ^~ /v1/ingest { return 403; }` on App Plane `:80` and unbuffered SSE proxying on `/v1/stream/alerts`.
  - `services/api/tests/test_api.py`: Added tests for ingest auth/validation/publish, alerts history, SSE delivery, and `API_MODE=query` / `API_MODE=ingest` route isolation.
- **Live Simulator CLI & Read-Only React UI**:
  - `services/generator/src/focus_shield_generator/stream_sim.py`: Added `focus-shield-stream-sim` CLI (`doomscrolling`, `ping_burst`, `late_night`, `poison_pill`, `all`) via private API or direct Kafka (`make stream-demo`).
  - `services/web-ui/src/components/LiveAlertsPanel.tsx` & `App.tsx`: Added strictly read-only live SSE alerts panel with connection status indicator and severity badges.
- **Infrastructure, Observability, CI/CD & ADR**:
  - Added `redpanda` (`v24.2.12`, `--overprovisioned --smp=1 --memory=512M`) and `stream-worker` to `infra/local/docker-compose.yml` and Helm chart (`templates/redpanda.yaml`, `templates/stream-worker.yaml`), tuning Airflow AWS demo memory limit to `2048Mi` for clean 8 GiB `m7i-flex.large` headroom.
  - Added Hot Path Grafana panels & Prometheus alert rules (`FocusShieldStreamDlqNonEmpty`, `FocusShieldStreamConsumerLagHigh`), synced identically across `infra/local/` and `infra/helm/focus-shield/files/`.
  - Added `stream-worker` to `.github/workflows/ci.yml` Docker build/publish matrix, updated `scripts/verify_m4_iac.sh`, updated `docs/RUNBOOK.md`, and authored `docs/adr/0005-kappa-lite-redpanda-streaming.md`.

## Key Decisions & Trade-offs
- See `docs/adr/0005-kappa-lite-redpanda-streaming.md`:
  - **Redpanda (Kafka wire protocol)** over Redis Streams for authentic partitioned Kafka semantics (`device_id` ordering, disk-first retention, consumer lag metrics) while staying JVM/ZooKeeper-free on `m7i-flex.large`.
  - **Kappa-Lite S3 Archiver** keeps M1–M6 Cold Path untouched as the reconciled historical source of truth while bulk 30-day backfills bypass real-time alerting by dropping directly to S3.
  - **Modular `API_MODE=query|ingest|all`** runs as a single pod (`all` + Nginx `403` on App Plane `:80`) today to minimize CI/maintenance overhead while allowing a 1-line Helm split into credential-isolated `query` and `ingest` Deployments in M8.

## Verification Evidence
- `.venv/bin/ruff check . && .venv/bin/mypy libs services` → `All checks passed!` / `Success: no issues found in 53 source files`
- `.venv/bin/pytest` → `58 passed in 0.63s`
- `.venv/bin/focus-shield-stream-sim --scenario all --dry-run` → `16` scenario records built cleanly
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → `0` lint errors, Vite production bundle built in `1.90s`
- `scripts/verify_m4_iac.sh` → `PASS` (Terraform root + bootstrap valid, Grafana/Prometheus 0 diff, Helm lint 0 failed, `30` rendered Kubernetes manifests valid, CI/CD YAML valid)

## Lessons Learned / Next Slice
- Sliding-window expiration tests should account for `ended_at - window_sec` cutoff semantics when validating cumulative escalation after cooldown windows.
- **Next Slice (M8)**: Replace the first mock sources with real collectors (`macos-window` via ActivityWatch or `pyobjc`, `calendar` via Google Calendar API / `.ics`, `browser-ext` Manifest V3, and optional Cloudflare Tunnel / Tailscale ingest path).
