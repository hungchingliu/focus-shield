# M5 Implementation Plan — Portfolio Polish & Interview Walkthrough Package

> Archived approved Antigravity plan artifact (machine-local paths normalized to repository-relative paths).

## Goal Description

Milestone 5 is the final portfolio milestone (`docs/SPEC.md` Section 9). It packages **FocusShield** into a polished, interview-ready public repository (`https://github.com/hungchingliu/focus-shield`) showcasing both:
1. **End-to-End Cloud DataHub Engineering** (AWS S3/SQS/DLQ → Python ETL → ClickHouse OLAP → Airflow Daily Rollups → PostgreSQL → FastAPI/OpenAPI → React UI → Prometheus/Grafana → Terraform/Helm on Graviton `k3s` → GitHub Actions CI/CD).
2. **Disciplined AI-Assisted Engineering Workflow** (spec-first design, ADRs, Planning gates, executable verification scripts, structured devlogs, and archived Antigravity artifacts across M0–M5).

---

## Proposed Changes

### 1. Pre-Public Privacy & Security Audit
- Audit all tracked files for credentials, API keys, `.env`, `*.tfvars`, `*.tfstate`, `*.pem`, `.jsonl.gz`, machine-local `/Users/...` paths, and former-employer mentions before public push.

### 2. Portfolio Root `README.md`
- CI/CD badge, clean end-to-end Mermaid architecture diagram, embedded React Web UI (`docs/agent-artifacts/m2-dashboard.png`) and Grafana Ops (`docs/agent-artifacts/m3-grafana-ops.png`) screenshots, Enterprise-to-AWS OSS mapping table, key engineering proof points, 5-minute local quickstart, repository tree, and curated `M0`–`M5` milestone/artifact archive table configured for `hungchingliu/focus-shield`.

### 3. Interview Demo Script & System Design Cheat Sheet (`docs/INTERVIEW_WALKTHROUGH.md`)
- Timed 10-minute live demo script (Architecture → React/ClickHouse Hybrid Serving → Swagger UI → Grafana & `verify_m3_resilience.sh` chaos proof → Terraform/Helm/CI/AI workflow).
- 8 high-frequency system-design Q&As grounded in real FocusShield code and metrics.

### 4. Mermaid Diagram & Doc Consistency Polish
- Update `docs/SPEC.md` status to `Complete (M0–M5 Delivered)` and remove `<br/>` HTML tags from its Mermaid diagram.
- Fix duplicate `S3` node ID in `docs/agent-artifacts/m3-plan.md` and remove `<br/>` / `&lt;` tags across `m2-plan.md` and `m3-plan.md`.
- Update `hungchingliu` GitHub/GHCR defaults across `docs/RUNBOOK.md`, `infra/terraform/variables.tf`, `infra/terraform/terraform.tfvars.example`, and `infra/helm/focus-shield/values.yaml`.

---

## Verification Plan
- Automated Markdown link & Mermaid HTML audit across `README.md` and `docs/**/*.md` (`0 broken links, 0 Mermaid HTML issues`).
- Full regression gate: `ruff check .`, `mypy libs services`, `pytest`, React `lint` + `build`, and `scripts/verify_m4_iac.sh`.
