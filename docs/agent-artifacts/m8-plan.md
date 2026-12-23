# Milestone M8 Plan — Real Telemetry Collectors (`macos-window` + `browser-ext`) & Zero-Ingress Edge Ingest

> **Branching & Release Isolation:** Developed on feature branch `feat/m8-real-collectors` while `main` + immutable tag `v1.0.0` (commit `b0b87f3`) and GHCR `:latest` / `:sha-b0b87f3` remain untouched for interviews.

## 1. Enterprise Security Decision: Keep Zero-Ingress Intact

Never open raw EC2 Security Group inbound ports (`0.0.0.0/0`). Opening host ports bypasses TLS termination, WAF/rate-limiting, and DDoS protection, breaks on ephemeral EC2 IP rotation, and forces browser extensions to hold cloud credentials inside the browser runtime.

Instead, M8 implements two complementary production patterns while keeping the EC2 Security Group at **0 inbound rules**:

1. **Local Endpoint Edge Hub (`services/collector/` + `services/browser-ext/`)**:
   - The Google Chrome Manifest V3 extension (`services/browser-ext/`) holds **zero cloud or AWS secrets** and posts domain-only tab intervals exclusively over loopback (`http://127.0.0.1:47123/v1/browser-events`, authenticated by a per-install Bearer token) to the local macOS Edge Collector (`services/collector/`).
   - The macOS Edge Collector tracks foreground macOS apps (`NSWorkspace` + `CGEventSource` idle timer, with zero-permission `lsappinfo` + `ioreg` fallback), suppresses generic `"Google Chrome"` macOS intervals while `browser-ext` is active (`dedupe_browser_apps = true`), applies privacy-by-design filtering (domain-only, Incognito/denylist drops, SHA-256 title hashing), buffers durably in a local **SQLite WAL spool** (`~/.focus-shield/spool.db`), and ships via pluggable `HybridTransport`:
     - **`http` (Live Hot Path)**: `POST /v1/ingest/events` → Redpanda → live SSE alerts + S3 Cold Archiver.
     - **`s3` (Always-On Cold Path, $0/mo when EC2 is OFF)**: Direct `s3:PutObject` of `.jsonl.gz` batches via an opt-in write-only IAM user scoped strictly to `raw/macos-window/*` and `raw/browser-ext/*`.
2. **Strict 3-Plane Cloud Split + Outbound Zero-Trust Tunnel (`infra/helm/`)**:
   - Opt-in dedicated `focus-shield-ingest` Deployment (`API_MODE=ingest`, **zero Postgres/ClickHouse secrets**).
   - Opt-in outbound-only `focus-shield-cloudflared` Deployment dialing Cloudflare Edge over TLS 1.3 and routing exclusively to `http://focus-shield-ingest:8000`, keeping EC2 Security Groups at **0 inbound rules**.

## 2. Deliverables

- `services/collector/` (`focus-shield-collector` Python workspace package + unit tests)
- `services/browser-ext/` (Google Chrome Manifest V3 TypeScript extension + unit tests + unpacked `dist/` bundle)
- `infra/helm/focus-shield/templates/{ingest-gateway.yaml,cloudflare-tunnel.yaml}` + `values.yaml`
- `infra/terraform/{variables.tf,iam.tf,outputs.tf}` (opt-in `enable_collector_s3_iam` write-only IAM policy)
- `.github/workflows/ci.yml` (`browser-ext-quality` job + split 3-plane Helm & `kubeconform` validation)
- `scripts/verify_m4_iac.sh` + `scripts/verify_m8_collectors.sh` + `docs/adr/0006-zero-ingress-edge-collectors.md` + `docs/RUNBOOK.md` + `README.md`
