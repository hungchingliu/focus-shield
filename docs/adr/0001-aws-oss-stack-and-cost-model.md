# ADR-0001: AWS + Open-Source Stack & Minimum-Cost Hosting Model

- **Status**: Accepted
- **Date**: 2026-12-14

## Context
FocusShield demonstrates an end-to-end event-driven datahub mirroring an enterprise Azure architecture (Azure Blob → Event Hub → ADX/KQL → Airflow → PostgreSQL → REST API → Terraform/Helm/CI/CD), while migrating to **AWS** and open-source data/OLAP engines at the lowest practical cost for a personal portfolio demo.

Managed enterprise AWS equivalents carry steep idle hourly baselines:
- AWS EKS control plane alone costs ~\$73/month before worker nodes.
- Amazon MWAA (Managed Airflow) starts around ~\$300/month.
- Managed OLAP / Kafka / RDS instances add \$50–\$200+/month even when idle.

## Decision
1. **Use managed AWS services only where serverless/free-tier pricing keeps cost near \$0**:
   - **AWS S3** (`us-east-1`, 7-day lifecycle expiry on raw logs) replacing Azure Blob.
   - **AWS SQS + Dead-Letter Queue** (S3 Event Notifications, 1M free requests/month) replacing Azure Event Hub for file-arrival eventing.
   - **AWS IAM (GitHub OIDC)** and **AWS Budgets** (\$5/month alert).
2. **Use open-source data & compute engines deployed via Helm on single-node `k3s`**:
   - **ClickHouse (OSS)** replacing Azure Data Explorer (ADX) with `ReplacingMergeTree` for at-least-once deduplication.
   - **PostgreSQL 16 (OSS)** for relational serving and idempotent Airflow upserts.
   - **Apache Airflow (OSS)** for scheduled daily OLAP rollups.
   - **Single EC2 Graviton (`t4g.medium` / `t4g.large`) in `us-east-1`** bootstrapped with `k3s` via Terraform, running real Helm charts for all workloads + Prometheus/Grafana.
   - **GitHub Container Registry (`ghcr.io`)** for free Docker image hosting.
3. **Local testing uses LocalStack + Docker Compose**:
   - LocalStack emulates S3 + SQS + S3→SQS event notifications locally so the exact `boto3` code runs unchanged in both local tests and AWS (switched only via `AWS_ENDPOINT_URL`).
4. **Ephemeral cloud demos**:
   - Provision and tear down AWS infrastructure on demand via `make aws-up` / `make aws-down` (`terraform apply` / `terraform destroy`) so idle cloud spend drops to \$0 between demos.

## Consequences
- **Positive**: 1:1 architectural parity with production Terraform + Kubernetes/Helm + AWS S3/SQS + OLAP/RDB/Airflow pipelines at ~\$0.03–\$0.06/hr on-demand (and \$0 locally).
- **Trade-offs**: Single-node `k3s` and single-node ClickHouse/PostgreSQL are not multi-AZ HA; this is explicitly acceptable for a demo and easily swapped for EKS/RDS/ClickHouse Cloud via Helm values in production.
