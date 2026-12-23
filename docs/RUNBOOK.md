# FocusShield — AWS Cost-Controlled Operations Runbook

This runbook documents how to spin up the full **FocusShield Screen Time DataHub** on **AWS (`us-east-1`)** using **Terraform** + **Helm on single-node `k3s`** for live demos or interviews, and how to tear it down cleanly to **\$0/month** afterward.

---

## 1. Cost Model & Instance Sizing (`ap-southeast-2` Sydney / `us-east-1`)

| Mode | AWS Components Running | `ap-southeast-2` Rate | `us-east-1` Rate | 2-Hour Demo (`ap-southeast-2`) | Idle / Post-Teardown |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **Local Dev** (`make up`) | Docker Compose + LocalStack (9 containers) | \$0.000 / hr | \$0.000 / hr | \$0.00 | \$0.00 / mo |
| **AWS Free Plan (`m7i-flex.large`)** | 1× EC2 `m7i-flex.large` (`amd64`, 2 vCPU / 8 GiB) + 30 GiB `gp3` + S3 + SQS/DLQ | ~\$0.129 / hr (Free Plan credits) | ~\$0.105 / hr (Free Plan credits) | **\$0.00 out-of-pocket** (~\$0.26 credits) | **\$0.00 / mo** after `down` |
| **Paid Plan (`t4g.large`)** | 1× EC2 Graviton `t4g.large` (`arm64`, 2 vCPU / 8 GiB) + 30 GiB `gp3` + S3 + SQS/DLQ | ~\$0.094 / hr | ~\$0.076 / hr | **~\$0.19** | **\$0.00 / mo** after `down` |
| **Ultra-Budget (`t4g.medium`)** | 1× EC2 Graviton `t4g.medium` (`arm64`, 2 vCPU / 4 GiB) + 30 GiB `gp3` + S3 + SQS/DLQ | ~\$0.051 / hr | ~\$0.042 / hr | **~\$0.10** | **\$0.00 / mo** after `down` |

*(Hourly totals include EC2 On-Demand + 30 GiB `gp3` EBS [`\$0.096/GB-mo` = `\$0.004/hr` in Sydney] + 1 in-use public IPv4 [`\$0.005/hr`]. S3 raw logs and SQS are effectively `\$0` under Free Tier.)*

### Why `t4g.large` Is the Default (Measured Container RSS)
Measured via `docker stats` on the FocusShield stack (excluding LocalStack, which is replaced by managed AWS S3/SQS):
- `focus-shield-airflow`: ~1.29 GiB idle (+400–600 MiB during DAG runs)
- `focus-shield-clickhouse`: ~0.90 GiB idle (+300–500 MiB during `FINAL` rollups)
- `postgres` + `grafana` + `api` + `prometheus` + `etl-worker` + `web-ui`: ~0.36 GiB combined
- Ubuntu OS + `k3s` + Traefik + CoreDNS: ~0.85 GiB
- **Total**: ~3.40 GiB idle / ~4.5 GiB under Airflow DAG load. `t4g.large` (8 GiB) prevents `OOMKilled` pods mid-demo for only ~\$0.06 more per 2-hour session.

### Built-in Cost Guardrails
1. **AWS Budgets (`\$5/month`)**: Terraform provisions `focus-shield-monthly-budget` alerting at **80% actual** and **100% forecasted** spend.
2. **S3 7-Day Lifecycle Expiry**: `raw/` objects expire automatically after 7 days; incomplete multipart uploads abort after 1 day.
3. **Zero NAT Gateway & Zero EKS Control Plane**: Uses the default VPC public subnet + single-node `k3s` (avoids ~\$32/mo NAT Gateway and ~\$73/mo EKS control plane fees).
4. **One-Command Teardown (`make aws-down`)**: S3 bucket has `force_destroy = true`, so `terraform destroy` deletes all demo logs, queues, IAM roles, EC2, and EBS volumes in one step.

---

## 2. Prerequisites (One-Time Setup)

1. **AWS Account & CLI**:
   - Install [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html).
   - Configure credentials (`aws configure` or `aws sso login`) with permissions to manage S3, SQS, IAM, EC2, VPC Security Groups, and AWS Budgets in `us-east-1`.
2. **Terraform >= 1.6**:
   - `brew install terraform` (verified with `terraform v1.14.0`).
3. **Container Images in GHCR**:
   - Push `main` to GitHub so `.github/workflows/ci.yml` publishes multi-arch (`linux/amd64,linux/arm64`) images to `ghcr.io/hungchingliu/focus-shield-*`.
   - Ensure the 5 packages (`focus-shield-etl-worker`, `focus-shield-api`, `focus-shield-airflow`, `focus-shield-web-ui`, `focus-shield-generator`) are set to **Public** in GitHub Packages (or add an `imagePullSecrets` token if keeping them private).

---

## 3. Enterprise Deployment via GitHub Actions CD (Recommended)

FocusShield includes a dedicated enterprise CD workflow ([`.github/workflows/deploy-aws.yml`](../.github/workflows/deploy-aws.yml)) with **separated infrastructure and container jobs** (`provision-infra` via Terraform + `deploy-helm` via keyless AWS SSM), **keyless GitHub OIDC**, **S3 remote state with native lockfile**, and **non-cancellable concurrency**.

### One-Time Bootstrap (`$0/mo` Permanent Resources)
Run `infra/terraform/bootstrap/` **once** (either from your Mac with `aws configure`, or directly in **AWS CloudShell** inside the AWS Console so no static AWS keys ever touch your laptop):

```bash
terraform -chdir=infra/terraform/bootstrap init
terraform -chdir=infra/terraform/bootstrap apply
```

This provisions two permanent `\$0/mo` resources that survive demo teardowns:
- `focus-shield-tfstate-<account_id>` (versioned, AES256-encrypted S3 remote state bucket)
- `focus-shield-github-deploy-role` (keyless GitHub OIDC role scoped strictly to `hungchingliu/focus-shield`)

### Configure GitHub Variables & Approval Gate (`aws-demo`)
In `https://github.com/hungchingliu/focus-shield`:
1. Go to **Settings → Secrets and variables → Actions → Variables tab** → add 3 **Repository variables** (shared by both the un-gated `1. Plan Infrastructure` job and the approval-gated `2. Apply Infrastructure` / `3. Deploy Containers` jobs):

| Variable | Value |
| :--- | :--- |
| `AWS_DEPLOY_ROLE_ARN` | Output `aws_deploy_role_arn` from bootstrap |
| `TF_STATE_BUCKET` | Output `tf_state_bucket` from bootstrap |
| `ADMIN_CIDR` *(optional)* | **Leave unset** (or set to `none`) for **zero-ingress SSM Port Forwarding** (recommended). Only set `<YOUR_PUBLIC_IP>/32` if you intentionally want direct public HTTP (`:80`). |

2. Go to **Settings → Environments → `aws-demo`** → enable **Required reviewers** (add `hungchingliu`) → **Save protection rules**.

### Run 2-Stage Plan → Review → Approve → Deploy from GitHub Actions
Go to **Actions → Deploy FocusShield to AWS → Run workflow**:
- **`action: plan`** *(default)* — Runs `1. Plan Infrastructure` only (zero spend) and prints the diff to the Job Summary.
- **`action: up`** — Runs `1. Plan Infrastructure` → **pauses for your review & Approve button on `aws-demo`** → `2. Apply Infra / Load State` applies that exact saved `tfplan` → `3. Deploy Containers & Helm` rolls out all 8 containers via AWS SSM + `helm upgrade --atomic`, seeds all 5 mock sources, triggers Airflow, and posts the SSM Port Forwarding command & portal URLs in the Job Summary.
- **`action: deploy-app`** — Skips Terraform completely and rolls out a new container `image_tag` (e.g., `sha-<short>`) via Helm only (after `aws-demo` approval).
- **`action: down`** — Generates a Terraform destroy plan → **pauses for your review & Approve button** → destroys all ephemeral AWS resources back to **\$0.00/mo**.

### Access Live Portals via Zero-Ingress AWS SSM Port Forwarding (Recommended)
With `ADMIN_CIDR` unset (`""`), `focus-shield-k3s-sg` has **zero public inbound ports** — immune to internet scanners and mobile hotspot IP rotations.

1. **One-time Mac setup**:
   ```bash
   brew install awscli
   brew install --cask session-manager-plugin
   ```
2. **One-time least-privilege IAM user (`focus-shield-ssm-operator`)**:
   In AWS Console → **IAM → Users → Create user** (`focus-shield-ssm-operator`), attach an inline policy granting **only** SSM Port Forwarding + EC2 instance lookup:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["ec2:DescribeInstances"],
         "Resource": "*"
       },
       {
         "Effect": "Allow",
         "Action": ["ssm:StartSession"],
         "Resource": [
           "arn:aws:ec2:ap-southeast-2:*:instance/*",
           "arn:aws:ssm:ap-southeast-2::document/AWS-StartPortForwardingSession"
         ]
       },
       {
         "Effect": "Allow",
         "Action": ["ssm:TerminateSession", "ssm:ResumeSession"],
         "Resource": "arn:aws:ssm:ap-southeast-2:*:session/${aws:username}-*"
       }
     ]
   }
   ```
   Create an access key for CLI use and configure locally:
   ```bash
   aws configure --profile focus-shield   # default region: ap-southeast-2
   ```
3. **Open the encrypted tunnels (strict App Plane vs. Ops/Dev Plane split)**:
   ```bash
   # Terminal 1 — App Plane only (Traefik :80 -> localhost:8080: React UI + /v1/*)
   AWS_PROFILE=focus-shield make aws-tunnel

   # Terminal 2 — Ops & Dev Plane (isolated NodePorts, never routed on :80)
   AWS_PROFILE=focus-shield make aws-tunnel-ops
   ```
   Then open locally in your browser:
   - **App Plane — React Screen Time UI**: `http://localhost:8080/`
   - **Ops Plane — Airflow DAG Ops UI**: `http://localhost:8081/` (`admin` / `admin_demo_change_me`)
   - **Ops Plane — Grafana Ops Dashboard**: `http://localhost:3001/`
   - **Dev/Ops Plane — FastAPI Swagger UI**: `http://localhost:8000/docs`

---

## 4. Alternative: Local CLI Bring-Up Procedure (`make aws-up`)

### Step 1: Configure `terraform.tfvars`
```bash
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
```
Edit `infra/terraform/terraform.tfvars` (gitignored):
- Set `admin_cidr = "<YOUR_PUBLIC_IP>/32"` (find yours via `curl -s https://checkip.amazonaws.com`).
- Set `budget_alert_email = "you@example.com"`.
- Set `ghcr_owner = "hungchingliu"`.
- **If using an AWS Free Plan account (no Paid Plan upgrade)**: also set `instance_type = "m7i-flex.large"` (2 vCPU / 8 GiB `amd64`, Free Plan eligible) and `enable_budget = false` (relying on your Root console \$5 budget).

### Step 2: Provision AWS Infrastructure
```bash
make aws-up
```
This runs `terraform init` + `terraform apply`, creating:
- S3 bucket `focus-shield-raw-logs-<aws-account-id>` (encrypted, private, 30-day lifecycle, S3→SQS notification)
- SQS main queue `focus-shield-ingest-queue` (`60s` visibility timeout, `maxReceiveCount = 3`) + `focus-shield-ingest-dlq`
- EC2 IAM Instance Profile (`focus-shield-k3s-node-profile`) with least-privilege S3/SQS + SSM permissions
- EC2 Graviton `t4g.large` instance with `k3s` + `helm` auto-installed via cloud-init (takes ~2 minutes after EC2 boot)
- Monthly \$5 AWS Budget alert

Capture the Terraform outputs:
```bash
terraform -chdir=infra/terraform output
```

### Step 3: Connect via AWS SSM & Deploy the Helm Chart
Open a shell on the EC2 `k3s` host (no SSH key or open port 22 needed):
```bash
# Copy exact command from `terraform -chdir=infra/terraform output -raw ssm_connect_command`
aws ssm start-session --region us-east-1 --target <EC2_INSTANCE_ID>
```

Inside the EC2 session:
```bash
sudo -i
source /etc/focus-shield/aws-env.sh

# Verify k3s node is Ready (~2 min after first boot)
kubectl get nodes

# Clone the repository (or copy infra/helm/focus-shield)
git clone https://github.com/hungchingliu/focus-shield.git /opt/focus-shield
cd /opt/focus-shield

# Deploy all 8 services using the Helm chart (uses EC2 IAM IMDSv2 — zero static AWS keys!)
helm upgrade --install focus-shield infra/helm/focus-shield \
  -n focus-shield --create-namespace \
  -f infra/helm/focus-shield/values-aws-demo.yaml \
  --set global.imageRegistry=ghcr.io/hungchingliu \
  --set aws.region="$AWS_REGION" \
  --set aws.s3Bucket="$S3_BUCKET" \
  --set aws.sqsQueueName="$SQS_QUEUE_NAME" \
  --set aws.sqsDlqName="$SQS_DLQ_NAME"

# Watch pods come up
kubectl -n focus-shield get pods -w
```

### Step 4: Seed All 5 Mock Sources (Up to 30-Day Backfill) & Trigger Airflow Rollup
Once all pods show `Running` / `1/1 Ready`:
```bash
# 1. Run the in-cluster generator Job (30 days × 5 sources = 150 .jsonl.gz batches -> S3 -> SQS -> ETL -> ClickHouse)
helm upgrade --install focus-shield infra/helm/focus-shield \
  -n focus-shield \
  -f infra/helm/focus-shield/values-aws-demo.yaml \
  --set global.imageRegistry=ghcr.io/hungchingliu \
  --set aws.region="$AWS_REGION" \
  --set aws.s3Bucket="$S3_BUCKET" \
  --set generatorJob.enabled=true \
  --set generatorJob.days=30 \
  --set generatorJob.profile=realistic

JOB_NAME=$(kubectl -n focus-shield get jobs -l app.kubernetes.io/component=generator --sort-by=.metadata.creationTimestamp -o jsonpath='{.items[-1].metadata.name}')
kubectl -n focus-shield wait --for=condition=complete "job/${JOB_NAME}" --timeout=300s
kubectl -n focus-shield logs "job/${JOB_NAME}"

# 2. Verify ETL Worker consumed all SQS notifications into ClickHouse
kubectl -n focus-shield logs deployment/focus-shield-etl-worker --tail=30

# 3. Trigger Airflow OLAP rollup DAG with auto_discover (rolls up every recently ingested date)
kubectl -n focus-shield exec deployment/focus-shield-airflow -- \
  airflow dags trigger daily_screentime_rollup --conf '{"auto_discover": true, "lookback_hours": 24}'
```

#### Flexible Backfill & Ongoing Scheduling Options (M6)
- **GitHub Actions AWS Backfill**: In **Actions → Deploy FocusShield to AWS**, set `seed_mock_data: true` and select `seed_days` (`1`, `7`, `14`, or `30`, default `30`). The workflow runs the generator Job, polls SQS until all batches drain into ClickHouse, and triggers Airflow with `{"auto_discover": true, "lookback_hours": 24}`.
- **Local Docker Compose Backfill**: Run `make seed-backfill` (or `SEED_DAYS=14 make seed-backfill`) to populate the local stack and roll up all dates into PostgreSQL.
- **Airflow Ops UI (`http://localhost:8081/`)**: Click **▶ Trigger DAG w/ config** on `daily_screentime_rollup` to fill in `days`, `start_date`/`end_date`, `metric_date`, or `auto_discover: true` via the typed form.
- **Optional Continuous Ingestion (`generatorCronJob`)**: Disabled by default (`generatorCronJob.enabled=false`) to keep ephemeral demos quiet. To enable periodic 6-hour realistic batches on long-lived clusters, pass `--set generatorCronJob.enabled=true` on `helm upgrade`.
- **Single-Node Capacity Guardrails (`m7i-flex.large`, 8 GiB RAM, `5Gi` ClickHouse PVC)**: A 30-day realistic backfill (~3,750 events) uses `< 15 MB` in ClickHouse and `< 2 MB` in PostgreSQL. The `5Gi` PVC comfortably holds ~15M–20M raw events (years of single-user data); for multi-tenant scale (>30M rows), expand `persistence.clickhouseSize` and replace `FINAL` scans with incremental `AggregatingMergeTree` materialized views.

#### Live Hot Path Streaming Demo (M7 — Redpanda + SSE Alerts)
- Keep Terminal 1 (`AWS_PROFILE=focus-shield make aws-tunnel`) open on `http://localhost:8080/` (App Plane — strictly read-only; `POST http://localhost:8080/v1/ingest/events` returns `403`).
- Keep Terminal 2 (`AWS_PROFILE=focus-shield make aws-tunnel-ops`) open so the private API is reachable on `http://localhost:8000` (NodePort `:30088`).
- In Terminal 3, fire live distraction, ping-burst, and late-night scenarios:
  ```bash
  make stream-demo
  # Or target a single scenario:
  SCENARIO=doomscrolling make stream-demo
  ```
- Within `< 1s`, watch alerts appear live in the **Live Streaming Alerts (Hot Path)** panel in React UI (`http://localhost:8080/`) via SSE and verify Redpanda consumer lag, alerts fired, and S3 archiver flushes in Grafana (`http://localhost:3001/`). Within ~30s, Consumer Group B (`focus-shield-s3-archiver`) flushes the streamed events into S3 → SQS → ETL → ClickHouse automatically.

### Step 5: Open the Live Demo URLs
Using `EC2_PUBLIC_IP` from `terraform output`:
- **React Screen Time Dashboard**: `http://<EC2_PUBLIC_IP>/`
- **FastAPI OpenAPI / Swagger UI**: `http://<EC2_PUBLIC_IP>/docs`
- **Grafana Operations Dashboard**: `http://<EC2_PUBLIC_IP>/grafana`
- **Airflow Web UI** (via SSM port-forward for security — not publicly exposed):
  ```bash
  # On the EC2 host or via SSM port-forwarding session:
  kubectl -n focus-shield port-forward svc/focus-shield-airflow 8080:8080
  ```

---

## 6. Real Telemetry Collectors (`macos-window` + Chrome MV3 `browser-ext`, M8)

To stream real screen time from your MacBook without opening EC2 Security Group ports or storing cloud secrets in Chrome:

### 6.1 Initialize & Run the macOS Edge Collector
```bash
# 1. Create ~/.focus-shield/config.toml (mode 0600) with a random loopback Bearer token
make collector-init

# Optional: install native pyobjc acceleration on macOS (falls back to zero-permission lsappinfo/ioreg if omitted)
uv sync --extra macos

# 2. Run foreground collector + local Chrome loopback receiver (127.0.0.1:47123)
make collector-run

# Or install as a background macOS user LaunchAgent (no sudo required):
uv run focus-shield-collector install-launchd
```

- **Local stack (`make up`)**: Default `ingest_url = "http://localhost:8000/v1/ingest/events"` streams live to Redpanda and triggers real-time SSE alerts in `http://localhost:3000/`.
- **Always-On `$0/mo` S3 Cold Path (when EC2 is OFF)**: Set `enable_collector_s3_iam = true` in Terraform to create the write-only IAM user `focus-shield-edge-collector` (`s3:PutObject` ONLY on `raw/macos-window/*` and `raw/browser-ext/*`), then configure `s3_bucket` and `aws_profile` in `~/.focus-shield/config.toml`. Events hold in `~/.focus-shield/spool.db` (SQLite WAL) and fall back to S3 automatically when HTTP is unreachable.

### 6.2 Load the Google Chrome Manifest V3 Extension
```bash
make ext-install && make ext-build
```
1. Open `chrome://extensions` in Google Chrome and enable **Developer mode**.
2. Click **Load unpacked** and select `services/browser-ext/dist/`.
3. Click the **FocusShield** extension icon, paste `local_token` from `make collector-init`, and click **Save**.
4. The extension tracks domain-only active tab intervals (no paths/queries, ignores Incognito, 60s heartbeat chunking) and posts exclusively to `http://127.0.0.1:47123/v1/browser-events`. While active, the macOS collector automatically suppresses generic `"Google Chrome"` window intervals (`dedupe_browser_apps = true`) to prevent double-counting.

### 6.3 Synced iPhone Screen Time (`ios-screentime` via macOS Biome SEGB v2 & `knowledgeC.db`, M9)
Capture real iPhone app usage without building a native iOS app (supports both macOS 15+ **Apple Biome `App.InFocus/remote` SEGB v2** and legacy macOS 12–14 `knowledgeC.db`):
1. On both **iPhone** and **Mac** (same Apple ID), enable **Settings → Screen Time → Share Across Devices**.
2. On **Mac**, for least-privilege background syncing (without granting Full Disk Access to Terminal or your general Python interpreter), build and load the dedicated signed macOS `.app` launcher:
   ```bash
   uv run focus-shield-collector install-launchd --app-bundle
   ```
   Then grant **System Settings → Privacy & Security → Full Disk Access** strictly to **`~/Applications/FocusShieldCollector.app`** and reload the agent (`launchctl kickstart -k gui/$(id -u)/com.focusshield.collector`). *(Or grant FDA temporarily to your Terminal for manual `make ios-check` / `make ios-sync` runs.)*
3. Run the pre-flight diagnostic to verify readability and discovered iOS devices:
   ```bash
   make ios-check
   ```
4. Enable continuous background sync in `~/.focus-shield/config.toml` (polls every 5 minutes with incremental `Z_PK` watermark and excludes local Mac rows to prevent double-counting):
   ```toml
   enable_ios_screentime = true
   ios_include_web_usage = true
   ```
   Or trigger a one-shot historical backfill immediately:
   ```bash
   DAYS=7 make ios-sync
   ```

### 6.4 Opt-In Split 3-Plane Ingest + Outbound Zero-Trust Tunnel on AWS `k3s`
To receive live HTTPS events on AWS while keeping `focus-shield-k3s-sg` at **0 inbound rules** and without keeping an SSM terminal open:
```bash
helm upgrade --install focus-shield infra/helm/focus-shield \
  -n focus-shield \
  -f infra/helm/focus-shield/values-aws-demo.yaml \
  --set api.mode=query \
  --set ingestGateway.enabled=true \
  --set cloudflareTunnel.enabled=true \
  --set secrets.cloudflareTunnelToken="<CLOUDFLARE_TUNNEL_TOKEN>"
```
Point the Cloudflare Zero Trust tunnel route exclusively to `http://focus-shield-ingest:8000` (which runs `API_MODE=ingest` with **zero PostgreSQL or ClickHouse secrets**).

---

## 5. Teardown Procedure (`make aws-down`)

Always tear down after your demo so idle AWS spend returns to **\$0.00/month**:

```bash
make aws-down
```

### Verify Zero Remaining Billable Resources
```bash
# Confirm EC2 instance is terminated
aws ec2 describe-instances --region us-east-1 \
  --filters "Name=tag:Project,Values=focus-shield" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query "Reservations[].Instances[].InstanceId"

# Confirm S3 bucket is removed
aws s3 ls | grep focus-shield || echo "No focus-shield S3 buckets remaining"

# Confirm SQS queues are removed
aws sqs list-queues --region us-east-1 --queue-name-prefix focus-shield || echo "No focus-shield SQS queues remaining"
```

---

## 6. Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| `etl-worker` logs `NoCredentialsError` in `k3s` | EC2 IMDSv2 hop limit too low | Terraform sets `http_put_response_hop_limit = 2` in `compute_k3s.tf`; verify via `aws ec2 describe-instances`. |
| `ImagePullBackOff` on `ghcr.io/*` pods | GHCR packages are private or `ghcr_owner` mismatch | Mark packages public in GitHub Packages or verify lowercase `global.imageRegistry=ghcr.io/<owner>`. |
| `airflow` or `clickhouse` pod `OOMKilled` | Running on `t4g.medium` (4 GiB) during DAG bursts | Switch `instance_type = "t4g.large"` in `terraform.tfvars` and re-run `make aws-up`. |
| `BucketAlreadyExists` during `terraform apply` | Explicit `s3_bucket_name` collides globally | Leave `s3_bucket_name = ""` in `terraform.tfvars` to auto-append your AWS account ID. |
| Messages piling up in `focus-shield-ingest-dlq` | Corrupt gzip or ClickHouse unavailable > 3 retries | Inspect `kubectl -n focus-shield logs deployment/focus-shield-etl-worker` and check Grafana's `SQS DLQ Depth` panel. |
