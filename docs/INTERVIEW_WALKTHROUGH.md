# FocusShield — 10-Minute Interview Demo & System Design Guide

Use this guide when walking through **FocusShield** live in a backend, data-platform, or cloud-architecture interview.

---

## Part 1: 10-Minute Live Demo Script

### Before the Call (2 minutes)
```bash
make up
make verify-m3
```
Have 4 browser tabs open:
1. `http://localhost:3000` (React Screen Time Dashboard)
2. `http://localhost:8000/docs` (FastAPI OpenAPI / Swagger UI)
3. `http://localhost:3001` (Grafana DataHub Operations Dashboard)
4. `http://localhost:8080` (Apache Airflow `daily_screentime_rollup` DAG)

### Minute 0–2: Architecture & Problem Framing
- Open [`README.md`](../README.md) and walk through the **Architecture Diagram** and **Enterprise-to-AWS Mapping Table**.
- Key framing: *"I rebuilt the core event-driven multi-source datahub architecture I operated in production — raw object landing → event notification → ETL worker → columnar OLAP → scheduled Airflow rollups → relational serving DB → REST API + UI + observability + Terraform/Helm/CI/CD — on AWS + open-source engines so I could prove every failure mode locally at `$0` and deploy to AWS on demand for `~$0.14` per 2-hour demo."*

### Minute 2–4: End-User Analytics & Hybrid Serving (`PostgreSQL` + `ClickHouse`)
- Show **React Web UI** (`http://localhost:3000`):
  - Click a date on the **Daily Trend Line Chart** and a bar on the **Category Bar Chart** to cross-filter the **Daily App Breakdown Table** (served fast from indexed **PostgreSQL** daily rollups).
  - Click any app row to open the **Raw Session Drawer** — explain that this specific drawer bypasses Postgres and queries **ClickHouse (`FINAL`)** directly for raw interval sessions (`started_at`, `ended_at`, `title`, `duration_sec`).
- Click the **Swagger UI** button (`http://localhost:8000/docs`) and show the clean separation of `Analytics (PostgreSQL)` vs. `Drill-down (ClickHouse)` tag groups, pre-filled examples, and standardized `ErrorEnvelope`.

### Minute 4–7: Resilience Proof — 5 Sources, Zero Double-Counting & Poison-Pill DLQ
- Show **Grafana Ops Dashboard** (`http://localhost:3001`):
  - Point out the deliberate separation between product UI (`:3000`) and engineering ops (`:3001`).
  - Highlight the 5 source series (`ios-screentime-mock`, `macos-window-mock`, `browser-ext-mock`, `chat-ping-mock`, `calendar-mock`), `p95` batch duration, invalid record counter, and live SQS Main vs. DLQ gauges.
- Optionally run `make verify-m3` live (takes ~34s) or walk through [`scripts/verify_m3_resilience.sh`](../scripts/verify_m3_resilience.sh):
  1. Re-uploads an identical batch → proves `focus_shield_etl_batches_total` increments while ClickHouse `FINAL` and Postgres `ON CONFLICT` stay 100% unchanged (0 double-counting).
  2. Uploads a `poison_pill` batch (10 valid + 2 malformed lines) → 10 valid rows ingest, `+2` recorded in `focus_shield_etl_records_total{status="invalid"}`.
  3. Uploads a `--corrupt-gzip` file → retried 3× by SQS → routed to `focus-shield-ingest-dlq` (`focus_shield_etl_dlq_total{reason="BadGzipFile"}` + live DLQ depth gauge) while a subsequent healthy batch ingests cleanly.

### Minute 7–10: Cloud IaC, FinOps & AI Co-Development Workflow
- Show [`infra/terraform/compute_k3s.tf`](../infra/terraform/compute_k3s.tf) (`t4g.large` Graviton, `IMDSv2` `http_put_response_hop_limit = 2`, SSM keyless access), [`infra/terraform/budget.tf`](../infra/terraform/budget.tf) (`$5/mo` alert), [`infra/helm/focus-shield/`](../infra/helm/focus-shield/), and [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) (5-job CI with `kubeconform` + multi-arch `amd64/arm64` GHCR publishing).
- Briefly show [`docs/SPEC.md`](SPEC.md), [`docs/adr/`](adr/), [`docs/devlog/`](devlog/), and [`AGENTS.md`](../AGENTS.md) to demonstrate disciplined, auditable AI-assisted engineering.

---

## Part 2: Deep-Dive System Design Q&A Cheat Sheet

### 1. Why use both ClickHouse AND PostgreSQL instead of one database?
- **ClickHouse** excels at high-volume append-only raw logs, columnar compression, time-partition pruning (`toYYYYMM(event_date)`), and scanning millions of events for daily OLAP rollups or deep raw session drill-downs.
- **PostgreSQL** excels at low-latency concurrent point lookups and transactional `INSERT ... ON CONFLICT DO UPDATE` serving for dashboard KPIs, trends, and breakdowns without putting heavy OLAP query pressure on the ingestion store.

### 2. How do you guarantee zero double-counting under SQS at-least-once delivery?
- **Ingest layer**: ClickHouse `ReplacingMergeTree(ingested_at)` keyed by `(event_date, source, device_id, event_id)` deduplicates identical `event_id`s on `FINAL` reads and background merges. Events crossing UTC midnight are split deterministically with `uuid5(NAMESPACE_URL, f"{event_id}:{segment_idx}")`.
- **Rollup layer**: Airflow's `daily_screentime_rollup` queries ClickHouse with `FINAL` and wraps all PostgreSQL `INSERT ... ON CONFLICT (...) DO UPDATE` statements in a single transaction, followed by `verify_rollup_quality` asserting `SUM(category) == SUM(device)`.

### 3. How do you handle poison pills without stalling the pipeline?
Two distinct isolation tiers:
- **Record-level malformed rows**: Validated per line via Pydantic; invalid lines log structured JSON warnings, increment `focus_shield_etl_records_total{source, status="invalid"}`, and are skipped so valid records in the same `.jsonl.gz` batch succeed.
- **File/transport-level failures** (corrupt gzip, S3/ClickHouse outages): The worker intentionally omits `sqs.delete_message()`. SQS retries up to `maxReceiveCount = 3` and automatically moves the message to `focus-shield-ingest-dlq`, firing the `FocusShieldDlqNonEmpty` Prometheus alert while healthy messages keep flowing.

### 4. Why file-drop ingestion (`S3 → SQS`) instead of Kafka / Kinesis streaming?
- **Trade-off**: File-drop batching (`.jsonl.gz` on S3 + SQS notifications) has higher latency (seconds–minutes vs. sub-second) and no strict partition-key ordering, **but** gives massive gzip compression (5–10× smaller storage/transfer), free immutable replay/backfill straight from S3, zero always-on broker cost (`~$0` vs. `$100+/mo` MSK/Kafka), and built-in DLQ handling — ideal for daily Screen Time / BI rollups.
- **When to add streaming**: Real-time alerting (e.g., sub-second focus-limit push notifications, live anomaly detection, or stateful 5-minute sliding windows) would justify adding Kafka/Kinesis + Flink/stream consumers alongside S3 cold storage.

### 5. How did you scale from 1 to 5 data sources with zero DB migrations?
- Used an **OCSF-style canonical event envelope** (`RawActivityEvent`) with strongly typed core columns (`source`, `device_id`, `app_name`, `category`, `started_at`, `ended_at`, `duration_sec`) plus a flexible `metadata_json` field for source-specific attributes (`pickups`, `domain`, `attendees`, `mentions`).
- Demonstrated **ETL-side schema adaptation** via `chat-ping-mock`, which uploads raw heartbeat pings (`RawPingEvent`) to S3 that `etl-worker` normalizes into intervals via `parse_raw_record_json()` before midnight splitting and ClickHouse insertion.

### 6. Why track `p95` latency in Grafana instead of average latency?
- Averages hide tail latency spikes (e.g., 95 fast batches at 20ms + 5 slow batches at 2s average only 119ms, masking user/pipeline pain).
- `p95` (calculated via `histogram_quantile(0.95, sum by (le, source) (rate(focus_shield_etl_batch_duration_seconds_bucket[5m])))`) surfaces the worst 5% of batches/requests while remaining less noisy than `p99` at low demo QPS.

### 7. How did you size AWS compute and enforce cloud cost controls?
- Profiled live container RSS via `docker stats`: the 8 AWS workloads + OS/`k3s` idle at `~3.40 GiB` and burst to `~4.5 GiB` during Airflow DAG runs → chose **`t4g.large`** (Graviton ARM64, 8 GiB RAM, `~$0.067/hr` = `~$0.14` per 2-hour demo) to eliminate OOM risk vs. `t4g.medium` (4 GiB).
- Eliminated fixed hourly baselines: no EKS control plane (`~$73/mo`), no NAT Gateway (`~$32/mo`), no MWAA (`~$300/mo`).
- Automated FinOps guardrails in Terraform: default resource tags for Cost Explorer, 7-day S3 lifecycle expiry, `$5/month` AWS Budget alert (80% actual / 100% forecasted), `force_destroy = true`, and `make aws-down` returning spend to `$0/mo`.

### 8. How do Terraform, Helm, GitHub OIDC, and AI co-development work together?
- **CI/CD**: GitHub Actions validates Python (`ruff`, strict `mypy`, `pytest`), React (`eslint`, `vite build`), Terraform (`fmt`, `validate`), and Helm (`helm lint`, `helm template`, `kubeconform -strict`) on every PR, and publishes multi-arch (`linux/amd64,linux/arm64`) images tagged by Git SHA to GHCR on `main`. In production, Terraform and Helm split into path-filtered workflows using keyless **GitHub OIDC** (`iam.tf`), remote S3 state locking, and `--atomic` Helm upgrades (or Argo CD GitOps).
- **AI Co-Development**: Enforced spec-first engineering (`docs/SPEC.md` + ADRs), Planning-gate approvals before edits, repo-wide boundaries (`AGENTS.md`), reusable closeout automation (`.agents/skills/devlog-commit/SKILL.md`), and executable verification scripts (`scripts/verify_m1..m4`) so every milestone is auditable and reproducible.
