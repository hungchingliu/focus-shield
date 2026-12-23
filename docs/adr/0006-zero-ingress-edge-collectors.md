# ADR 0006 — Zero-Ingress Endpoint Edge Hub (`macos-window` + `browser-ext`) & Split Ingest Gateway

- **Status:** Accepted (Milestone M8)
- **Date:** 2026-12-18

## Context

Through Milestone M7, FocusShield operated exclusively on deterministic synthetic telemetry (`focus-shield-generator` and `focus-shield-stream-sim`) with **zero public inbound Security Group rules** on AWS EC2 (`admin_cidr = ""`, accessed via AWS SSM Port Forwarding).

Transitioning to real personal telemetry from a macOS workstation (`macos-window`) and Google Chrome (`browser-ext`) introduces two architectural tensions:
1. Opening raw EC2 Security Group ports (`0.0.0.0/0:80` or `:443`) to let a Chrome extension push telemetry directly to AWS would bypass TLS/WAF/DDoS protection, expose the k3s host IP, break on every ephemeral EC2 teardown/rebuild, and force cloud credentials into the browser runtime.
2. Personal laptops go offline, sleep, and operate while the ephemeral AWS EC2 demo cluster is intentionally torn down (`action: down`) to stay within AWS Free Plan credits (`$0/mo`).

## Decision

Keep the AWS EC2 Security Group at **0 inbound rules** and adopt a two-pillar enterprise telemetry architecture:

1. **Local Endpoint Edge Hub (`services/collector/` + `services/browser-ext/`)**:
   - The Google Chrome Manifest V3 extension (`services/browser-ext/`) holds **zero cloud or AWS secrets**, requests minimal permissions (`tabs`, `idle`, `alarms`, `storage` + `http://127.0.0.1:47123/*`), strips all URLs to domain-only, ignores Incognito tabs, persists active session state in `chrome.storage.session` across MV3 worker sleep, and chunks continuous sessions every 60s via `chrome.alarms`.
   - The local macOS Edge Collector (`services/collector/`, user-level `launchd` agent) runs a loopback-only (`127.0.0.1:47123`) receiver authenticated via a per-install Bearer token (`hmac.compare_digest`), captures macOS foreground apps via `NSWorkspace` + hardware idle time via `CGEventSourceSecondsSinceLastEventType` (with stdlib `lsappinfo` + `ioreg` fallback — zero invasive macOS permissions required by default), suppresses generic `"Google Chrome"` macOS intervals while `browser-ext` is active (`dedupe_browser_apps = true`) to prevent double-counting, hashes window titles (`sha256:<12hex>`), and persists every interval in a local **SQLite WAL spool** (`~/.focus-shield/spool.db`).
   - Upstream shipping uses a pluggable **`HybridTransport`** (default):
     - **Hot Path (`HttpIngestTransport`)**: `POST /v1/ingest/events` → Redpanda → live SSE alerts + S3 Cold Archiver (works against local Docker `:8000`, SSM tunnel `:8000`, or Zero-Trust HTTPS).
     - **Cold Path Fallback (`S3ColdTransport`, `$0/mo` when EC2 is OFF)**: Direct `s3:PutObject` of `.jsonl.gz` batches using an opt-in write-only IAM user (`focus-shield-edge-collector`) scoped strictly to `raw/macos-window/*` and `raw/browser-ext/*` (no read, list, or delete permissions).

2. **Strict 3-Plane Cloud Split + Outbound Zero-Trust Tunnel (`infra/helm/`)**:
   - Opt-in dedicated `focus-shield-ingest` Deployment (`ingestGateway.enabled: true`, `API_MODE=ingest`) mounting **only** `focus-shield-ingest-secret` (`INGEST_API_KEY`) + `KAFKA_BOOTSTRAP_SERVERS`, with **zero PostgreSQL or ClickHouse credentials**.
   - Opt-in outbound-only `focus-shield-cloudflared` Deployment (`cloudflareTunnel.enabled: true`) dialing Cloudflare Edge over TLS 1.3 and routing solely to `http://focus-shield-ingest:8000` (or private Tailscale WireGuard sidecar), preserving **0 EC2 inbound rules** even for 24/7 live HTTPS ingest.

## Consequences

- **Positive:** Zero cloud secrets in Chrome; zero open EC2 Security Group ports; zero data loss across laptop sleep, Wi-Fi drops, or AWS EC2 teardown; prevents browser/OS screen-time double-counting; strictly bounded blast radius on `focus-shield-ingest`.
- **Trade-offs:** Requires running the lightweight local `focus-shield-collector` agent on macOS alongside Chrome (standard Datadog/OTel workstation agent pattern); live Redpanda alerts require either local Docker or an active cloud cluster, while Cold Path S3 archival runs 24/7 at `$0/mo`.
