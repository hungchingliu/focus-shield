#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

TF_DIR="infra/terraform"
HELM_CHART="infra/helm/focus-shield"

DOCKER_BIN="$(command -v docker || true)"
if [[ -z "$DOCKER_BIN" && -x "/Applications/Docker.app/Contents/Resources/bin/docker" ]]; then
  DOCKER_BIN="/Applications/Docker.app/Contents/Resources/bin/docker"
fi

PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

run_helm() {
  if command -v helm >/dev/null 2>&1; then
    helm "$@"
  elif [[ -n "$DOCKER_BIN" ]]; then
    "$DOCKER_BIN" run --rm -v "${ROOT_DIR}:/workspace" -w /workspace alpine/helm:3.16.4 "$@"
  else
    echo "ERROR: Neither 'helm' nor 'docker' is available to validate Helm charts." >&2
    exit 1
  fi
}

echo "==> [1/5] Verifying Terraform formatting and configuration (${TF_DIR} + bootstrap)"
terraform -chdir="${TF_DIR}" fmt -check -recursive
if [[ ! -d "${TF_DIR}/.terraform" ]]; then
  terraform -chdir="${TF_DIR}" init -backend=false -input=false
fi
terraform -chdir="${TF_DIR}" validate
if [[ ! -d "${TF_DIR}/bootstrap/.terraform" ]]; then
  terraform -chdir="${TF_DIR}/bootstrap" init -backend=false -input=false
fi
terraform -chdir="${TF_DIR}/bootstrap" validate

echo "==> [2/5] Verifying Grafana dashboard & Prometheus alert parity between local and Helm chart"
diff -u infra/local/grafana/dashboards/focus-shield-ops.json "${HELM_CHART}/files/focus-shield-ops.json"
diff -u infra/local/prometheus/alert_rules.yml "${HELM_CHART}/files/alert_rules.yml"

echo "==> [3/5] Linting Helm chart (default, AWS demo + seed, and split 3-plane + Zero-Trust tunnel)"
run_helm lint "${HELM_CHART}"
run_helm lint "${HELM_CHART}" -f "${HELM_CHART}/values-aws-demo.yaml" --set generatorJob.enabled=true --set generatorCronJob.enabled=true
run_helm lint "${HELM_CHART}" -f "${HELM_CHART}/values-aws-demo.yaml" \
  --set api.mode=query \
  --set ingestGateway.enabled=true \
  --set cloudflareTunnel.enabled=true \
  --set secrets.cloudflareTunnelToken=ci-dummy-token

echo "==> [4/5] Rendering Kubernetes manifests via helm template and validating YAML"
TMP_RENDER="$(mktemp /tmp/focus-shield-helm-render.XXXXXX.yaml)"
TMP_SPLIT_RENDER="$(mktemp /tmp/focus-shield-helm-split.XXXXXX.yaml)"
trap 'rm -f "$TMP_RENDER" "$TMP_SPLIT_RENDER"' EXIT

run_helm template focus-shield "${HELM_CHART}" \
  -f "${HELM_CHART}/values-aws-demo.yaml" \
  --set global.imageRegistry=ghcr.io/example-user \
  --set aws.s3Bucket=focus-shield-raw-logs-123456789012 \
  --set generatorJob.enabled=true \
  --set generatorCronJob.enabled=true > "$TMP_RENDER"

run_helm template focus-shield "${HELM_CHART}" \
  -f "${HELM_CHART}/values-aws-demo.yaml" \
  --set global.imageRegistry=ghcr.io/example-user \
  --set aws.s3Bucket=focus-shield-raw-logs-123456789012 \
  --set api.mode=query \
  --set ingestGateway.enabled=true \
  --set cloudflareTunnel.enabled=true \
  --set secrets.cloudflareTunnelToken=ci-dummy-token > "$TMP_SPLIT_RENDER"

"$PYTHON_BIN" - "$TMP_RENDER" "$TMP_SPLIT_RENDER" <<'PY'
import sys
import yaml

rendered_path, split_path = sys.argv[1], sys.argv[2]
with open(rendered_path, encoding="utf-8") as fh:
    docs = [doc for doc in yaml.safe_load_all(fh) if doc is not None]

kinds = {(d.get("kind"), d.get("metadata", {}).get("name")) for d in docs}
expected = {
    ("Secret", "focus-shield-credentials"),
    ("ConfigMap", "focus-shield-clickhouse-init"),
    ("ConfigMap", "focus-shield-postgres-init"),
    ("ConfigMap", "focus-shield-web-ui-nginx"),
    ("ConfigMap", "focus-shield-prometheus-config"),
    ("ConfigMap", "focus-shield-grafana-provisioning"),
    ("ConfigMap", "focus-shield-grafana-dashboard"),
    ("StatefulSet", "focus-shield-clickhouse"),
    ("StatefulSet", "focus-shield-postgres"),
    ("StatefulSet", "focus-shield-redpanda"),
    ("Deployment", "focus-shield-etl-worker"),
    ("Deployment", "focus-shield-stream-worker"),
    ("Deployment", "focus-shield-airflow"),
    ("Deployment", "focus-shield-api"),
    ("Deployment", "focus-shield-web-ui"),
    ("Deployment", "focus-shield-prometheus"),
    ("Deployment", "focus-shield-grafana"),
    ("Ingress", "focus-shield-ingress"),
    ("Job", "focus-shield-seed-1"),
    ("CronJob", "focus-shield-generator-cron"),
}
missing = expected - kinds
assert not missing, f"Missing expected Kubernetes manifests: {sorted(missing)}"

with open(split_path, encoding="utf-8") as fh:
    split_docs = [doc for doc in yaml.safe_load_all(fh) if doc is not None]

split_kinds = {(d.get("kind"), d.get("metadata", {}).get("name")) for d in split_docs}
expected_split = {
    ("Secret", "focus-shield-ingest-secret"),
    ("Service", "focus-shield-ingest"),
    ("Deployment", "focus-shield-ingest"),
    ("Secret", "focus-shield-tunnel-secret"),
    ("Deployment", "focus-shield-cloudflared"),
}
missing_split = expected_split - split_kinds
assert not missing_split, f"Missing split-plane manifests: {sorted(missing_split)}"

# Verify focus-shield-ingest pod has ZERO Postgres or ClickHouse secrets.
ingest_dep = next(
    d for d in split_docs
    if d.get("kind") == "Deployment" and d.get("metadata", {}).get("name") == "focus-shield-ingest"
)
env_names = {
    e["name"] for e in ingest_dep["spec"]["template"]["spec"]["containers"][0].get("env", [])
}
assert not any(name.startswith(("POSTGRES_", "CLICKHOUSE_")) for name in env_names), (
    f"Ingest gateway must not hold DB credentials: {sorted(env_names)}"
)
print(
    f"Validated {len(docs)} default manifests and {len(split_docs)} split 3-plane manifests "
    f"(zero DB secrets on focus-shield-ingest)."
)
PY

echo "==> [5/5] Validating GitHub Actions CI & CD workflow YAML syntax"
"$PYTHON_BIN" - .github/workflows/ci.yml .github/workflows/deploy-aws.yml <<'PY'
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as fh:
    ci = yaml.safe_load(fh)
assert "jobs" in ci and len(ci["jobs"]) == 6, f"Expected 6 CI jobs, found {list(ci.get('jobs', {}))}"

with open(sys.argv[2], encoding="utf-8") as fh:
    cd = yaml.safe_load(fh)
assert set(cd.get("jobs", {}).keys()) == {"plan-infra", "apply-infra", "deploy-helm"}, (
    f"Unexpected CD jobs: {list(cd.get('jobs', {}))}"
)
print(
    f"Validated CI ({', '.join(ci['jobs'].keys())}) and "
    f"CD ({', '.join(cd['jobs'].keys())}) workflows."
)
PY

echo "PASS: M4 Terraform, Helm chart, Kubernetes manifests, and CI workflow validated."
