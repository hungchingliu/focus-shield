# M8 — Real Telemetry Collectors (`macos-window` + Chrome MV3 `browser-ext`) & Zero-Ingress Edge Ingest

- **Date**: 2026-12-18
- **Status**: Complete (on feature branch `feat/m8-real-collectors`; `main` & tag `v1.0.0` preserved untouched for interviews)
- **Archived Artifacts**: `docs/agent-artifacts/m8-plan.md`, `docs/agent-artifacts/m8-walkthrough.md`

## Goal
Transition FocusShield from synthetic-only telemetry to real personal macOS desktop and Google Chrome domain tracking using an enterprise zero-ingress Endpoint Edge Hub + Split Ingest Gateway architecture.

## What Was Built
- **`services/collector/` (`focus-shield-collector`)**:
  - `sensors.py`: Cross-platform `WindowSensor` protocol + `MacOSWindowSensor` (uses `AppKit.NSWorkspace` + `Quartz.CGEventSourceSecondsSinceLastEventType` when `pyobjc` is installed, with zero-permission `lsappinfo` + `ioreg` fallback) + `StaticWindowSensor` for deterministic Linux CI tests.
  - `privacy.py` & `categorizer.py`: Domain-only URL extraction (strips paths/queries/credentials, drops internal schemes), default SHA-256 window title hashing (`sha256:<12hex>`), app/domain denylists (`1Password`, `Keychain Access`, `loginwindow`, `accounts.google.com`), and deterministic app/domain categorization with TOML overrides.
  - `aggregator.py`: Session interval coalescer with idle cutoff, laptop sleep detection, `max_chunk_sec` rollover, UTC midnight splitting (`split_event_at_utc_midnight`), deterministic UUIDv5 `event_id`, and **`dedupe_browser_apps = true`** suppressing generic `"Google Chrome"` macOS intervals while `browser-ext` heartbeats are active.
  - `spool.py` & `transport.py`: Thread-safe local SQLite WAL durability spool (`~/.focus-shield/spool.db`) with exponential retry backoff + pluggable `HttpIngestTransport`, `S3ColdTransport` (`.jsonl.gz` via `build_raw_s3_key`), and `HybridTransport` (live Hot Path first, `$0/mo` S3 Cold Path fallback when offline/EC2 off).
  - `local_http.py`, `launchd.py`, `runner.py`, `cli.py`: Loopback-only (`127.0.0.1:47123`) Chrome receiver (`GET /health`, `POST /v1/browser-events` with `hmac.compare_digest` Bearer auth), user-level macOS `launchd` LaunchAgent installer, and `focus-shield-collector` CLI (`init`, `run`, `flush`, `status`, `install-launchd`, `uninstall-launchd`).
- **`services/browser-ext/` (Google Chrome Manifest V3)**:
  - Minimal permissions (`tabs`, `idle`, `alarms`, `storage` + `http://127.0.0.1:47123/*`), zero `<all_urls>`, zero content scripts, zero cloud secrets.
  - `chrome.storage.session` active session persistence across MV3 30s service-worker sleep, 60-second `chrome.alarms` heartbeat chunking (triggers live `doomscrolling_streak` alerts while watching without tripping `ping_burst`), Incognito exclusion, bounded offline retry queue in `chrome.storage.local`, and dark-mode popup UI.
- **Zero-Ingress 3-Plane Cloud IaC & CI**:
  - `infra/helm/focus-shield/templates/{ingest-gateway.yaml,cloudflare-tunnel.yaml}`: Opt-in isolated `focus-shield-ingest` Deployment (`API_MODE=ingest`, dedicated `focus-shield-ingest-secret`, zero Postgres/ClickHouse secrets) + opt-in outbound-only `focus-shield-cloudflared` Zero-Trust Tunnel keeping EC2 SG at 0 inbound rules.
  - `infra/terraform/{variables.tf,iam.tf,outputs.tf}`: Opt-in `enable_collector_s3_iam` write-only IAM user/policy granting `s3:PutObject` solely under `raw/macos-window/*` and `raw/browser-ext/*`.
  - `.github/workflows/ci.yml`, `scripts/verify_m4_iac.sh`, `scripts/verify_m8_collectors.sh`, `Makefile`, `docs/adr/0006-zero-ingress-edge-collectors.md`, `docs/RUNBOOK.md`, `README.md`.

## Key Decisions & Trade-offs
- See [`docs/adr/0006-zero-ingress-edge-collectors.md`](../adr/0006-zero-ingress-edge-collectors.md) — rejected opening EC2 Security Group inbound ports in favor of Local Endpoint Edge Hub (zero cloud secrets in Chrome) + Split Ingest Gateway + Outbound Zero-Trust Tunnel + Write-Only S3 Cold Fallback.
- Kept `ingestGateway.enabled: false`, `cloudflareTunnel.enabled: false`, and `enable_collector_s3_iam = false` by default so single-node demos stay lightweight while CI validates both default and split 3-plane modes.

## Verification Evidence
- `.venv/bin/ruff check . && .venv/bin/mypy libs services && .venv/bin/pytest` → 0 lint errors, 0 mypy errors across 70 source files, 70 tests passed.
- `npm --prefix services/browser-ext run lint && test && build` → 0 ESLint errors, 4/4 unit tests passed, unpacked Chrome MV3 bundle built cleanly (`dist/`).
- `npm --prefix services/web-ui run lint && build` → 0 lint errors, Vite build passed.
- `scripts/verify_m4_iac.sh` → Terraform root + bootstrap valid, Helm lint 0 failed across default/AWS/split-3-plane modes, 30 default + 33 split manifests validated (asserted zero DB secrets on `focus-shield-ingest`), 6 CI + 3 CD jobs valid.
- `scripts/verify_m8_collectors.sh` (live 11-service Docker Compose stack) → **PASS** (`macos-window=2`, `browser-ext=22`, `live_alerts=1` `doomscrolling_streak`, S3 Cold Path fallback verified, `privacy_leaks=0`).

## Lessons Learned / Next Slice
- **`lsappinfo` beats `osascript` on modern macOS**: `System Events` triggers macOS Automation prompts, whereas `lsappinfo front` + `lsappinfo info` works with zero macOS permissions even inside sandboxed shells.
- **Canonical S3 key prefix alignment**: Verified `build_raw_s3_key` emits `raw/<source>/dt=YYYY-MM-DD/<batch_id>.jsonl.gz` (not `raw/source=<source>/...`), ensuring the write-only Terraform IAM policy matches exact runtime S3 keys.
- **Next slice (M9 ideas)**: Server-side Airflow Google Calendar / `.ics` pull connector, optional Tailscale Helm sidecar chart value alongside `cloudflared`, or macOS `knowledgeC.db` iPhone Screen Time exporter.
