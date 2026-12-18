# Milestone M8 Walkthrough — Real macOS + Chrome Collectors & Zero-Ingress Edge Ingest

- **Date:** 2026-12-18
- **Branch:** `feat/m8-real-collectors` (keeping `main` / `v1.0.0` at `b0b87f3` untouched for interview demos)
- **Verification Script:** `scripts/verify_m8_collectors.sh` (`make verify-m8`)

## What Was Verified

### 1. Static Quality Gates (Python, Chrome MV3 Extension, React Web UI)
- `ruff check .` → **All checks passed!**
- `mypy libs services` → **Success: no issues found in 70 source files** (strict mode)
- `pytest` → **70 passed** (including 12 new collector unit tests covering domain extraction, SHA-256 title hashing, denylist filtering, Chrome browser-app deduplication, UTC midnight splitting, SQLite WAL spool backoff/acking, HTTP/S3/Hybrid transports, loopback `401`/`202` auth, and `launchd` plist generation)
- `npm --prefix services/browser-ext run lint && test && build` → **0 ESLint errors, 4/4 domain & privacy unit tests passed, `tsc --noEmit` + `esbuild` bundle produced `dist/{manifest.json,background.js,popup.html,popup.js}` (~14 KB)**
- `npm --prefix services/web-ui run lint && build` → **0 lint errors, Vite production bundle succeeded**

### 2. Infrastructure & 3-Plane Security Gate (`scripts/verify_m4_iac.sh`)
- `terraform fmt -check -recursive && terraform validate` (root + bootstrap) → **Valid**, including opt-in `enable_collector_s3_iam` write-only IAM policy scoped strictly to `raw/macos-window/*` and `raw/browser-ext/*`.
- `helm lint` + `helm template`:
  - **30** default Kubernetes manifests validated.
  - **33** split 3-plane + Zero-Trust tunnel manifests validated (`focus-shield-ingest` + `focus-shield-ingest-secret` + `focus-shield-cloudflared` + `focus-shield-tunnel-secret`), programmatically asserting **zero PostgreSQL or ClickHouse secrets** on `focus-shield-ingest`.
- All **6** GitHub Actions CI jobs (`python-quality`, `web-ui-quality`, `browser-ext-quality`, `terraform-validate`, `helm-validate`, `docker-build-publish`) and **3** CD jobs validated.

### 3. Native macOS Sensor Smoke Test
- Tested `MacOSWindowSensor().sample()` directly on macOS without Accessibility, Automation, or Screen Recording permissions.
- Discovered that `osascript` (`System Events`) triggers macOS Automation restrictions; replaced the stdlib fallback with `lsappinfo front` + `lsappinfo info -only name -only bundleid` + `ioreg -c IOHIDSystem`, which returned a live `WindowSample` with **zero macOS permission prompts**.

### 4. Live 11-Service Local Stack End-to-End Verification (`scripts/verify_m8_collectors.sh`)
Against the full local Docker Compose stack (`LocalStack`, `ClickHouse`, `PostgreSQL`, `Redpanda`, `ETL Worker`, `Stream Worker`, `Airflow`, `FastAPI`, `Web UI`, `Prometheus`, `Grafana`):
1. **Real TCP Loopback Auth (`127.0.0.1:47199`)**: `GET /health` → `200 OK`; unauthenticated `POST /v1/browser-events` → `401 Unauthorized`; authenticated batch (22 × 60s YouTube chunks + 1 Incognito Reddit tab + 1 `accounts.google.com` tab) → `202 Accepted` (`{"accepted": 22, "dropped": 2}`).
2. **Hot Path Streaming Alert**: Collector flushed `23` spooled events (`22` `browser-ext` + `1` `macos-window`, dropping `1Password`) via `HttpIngestTransport` to `POST /v1/ingest/events` → Redpanda → Stream Worker fired and persisted **`1` live `doomscrolling_streak` alert** in PostgreSQL `focus_alerts`.
3. **Offline SQLite WAL Retention + S3 Cold Path Fallback**: Configured unreachable HTTP ingest (`127.0.0.1:1`), confirmed event held safely in SQLite WAL (`pending=1`), then triggered `HybridTransport` S3 fallback → uploaded `raw/macos-window/dt=2026-12-18/collector-*.jsonl.gz` to LocalStack S3 → SQS → ETL Worker → ClickHouse.
4. **ClickHouse Persistence & Zero Privacy Leaks**: Verified `macos-window=2` and `browser-ext=22` rows in `focus_shield.raw_activity_events FINAL` with **0 privacy leaks** (zero `1Password`, zero Incognito `reddit.com`, zero `accounts.google.com`, zero raw `"Secret"` titles, zero `watch?v=` query strings).
5. Cleanly tore down local Docker Compose stack (`docker compose down -v`).
