# M5 — Portfolio Polish & Interview Walkthrough Package

- **Date**: 2026-12-15
- **Status**: Complete
- **Archived Artifacts**: `docs/agent-artifacts/m5-plan.md`, `docs/agent-artifacts/m5-walkthrough.md`

## Goal
Package FocusShield into an interview-ready public GitHub repository (`https://github.com/hungchingliu/focus-shield`) with a comprehensive root `README.md`, a 10-minute live interview demo & Q&A guide, clean Mermaid architecture visuals across all docs, and a pre-public privacy/security audit.

## What Was Built
- **Portfolio Root `README.md`**: Added CI/CD badge, end-to-end Mermaid architecture diagram, embedded live React Web UI (`docs/agent-artifacts/m2-dashboard.png`) and Grafana Ops (`docs/agent-artifacts/m3-grafana-ops.png`) screenshots, Enterprise-to-AWS OSS mapping table, key engineering proof points, 5-minute local quickstart, repository map, and full `M0`–`M5` milestone & artifact index.
- **Interview Walkthrough Guide (`docs/INTERVIEW_WALKTHROUGH.md`)**: Created a timed 10-minute live demo script plus 8 concise, metric-backed system-design Q&As covering hybrid ClickHouse/PostgreSQL serving, zero double-counting proofs, two-tier poison-pill handling, file-drop vs. streaming trade-offs, OCSF-style schema normalization, `p95` latency, FinOps `t4g.large` sizing, and Terraform/Helm/OIDC/Antigravity co-development.
- **Diagram & Doc Polish**: Fixed the duplicate `S3` node ID bug in `docs/agent-artifacts/m3-plan.md`, removed HTML `<br/>` / `&lt;` tags across `docs/SPEC.md`, `docs/agent-artifacts/m2-plan.md`, and `docs/agent-artifacts/m3-plan.md`, marked `docs/SPEC.md` as `Complete (M0–M5 Delivered)`, and configured `hungchingliu` GitHub/GHCR defaults across `docs/RUNBOOK.md`, `infra/terraform/`, and `infra/helm/focus-shield/values.yaml`.
- **Pre-Public Privacy & Security Audit**: Verified zero secrets, zero real credentials, zero local `/Users/...` paths, zero former-employer names, and zero `.env` / `*.tfvars` / `*.tfstate` / `*.pem` / `.jsonl.gz` files in tracked Git content.

## Key Decisions & Trade-offs
- **Separate `docs/INTERVIEW_WALKTHROUGH.md` from `README.md`**: Keeps `README.md` crisp and scannable for recruiters and GitHub visitors while giving the author a dedicated live-demo script and deep-dive Q&A reference.
- **Plain-label, flat-subgraph Mermaid diagrams**: Standardized every Mermaid diagram in the repository to avoid HTML tags and cross-boundary nested subgraph edges so diagrams render reliably across GitHub, VS Code, and Antigravity.

## Verification Evidence
- Pre-public `git grep` & `git ls-files` security/privacy scan → **PASS** (0 secrets, 0 local paths, 0 ignored secret/state files tracked).
- Markdown link & Mermaid audit across all 23 Markdown files (`README.md` + `docs/**/*.md`) → **PASS** (`0 broken links, 0 Mermaid HTML issues`).
- `.venv/bin/ruff check . && .venv/bin/mypy libs services && .venv/bin/pytest` → **PASS** (`All checks passed!`, 40 files clean, `42 passed`).
- `npm --prefix services/web-ui run lint && npm --prefix services/web-ui run build` → **PASS** (0 ESLint errors; Vite build succeeded).
- `scripts/verify_m4_iac.sh` → **PASS** (`terraform fmt`/`validate` OK; `helm lint` 0 failed; 25 K8s manifests & 5 CI jobs validated).

## Lessons Learned / Next Steps
- **Mermaid Node ID Collisions**: Even valid-looking Mermaid diagrams silently corrupt layout when a node ID (e.g., `S3`) is reused across a subgraph and an outer node, or when edges target a nested subgraph whose children also emit outward edges. Auditing all diagrams programmatically in M5 prevented broken visuals in the public portfolio.
- **Project Complete (`M0`–`M5`)**: FocusShield is ready to push to `https://github.com/hungchingliu/focus-shield` and demo live locally (`make up && make verify-m3`) or on AWS (`make aws-up` / `make aws-down`).
