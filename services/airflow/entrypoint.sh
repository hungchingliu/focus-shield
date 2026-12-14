#!/usr/bin/env bash
set -euo pipefail

airflow db migrate

airflow users create \
  --username "${AIRFLOW_ADMIN_USER:-admin}" \
  --password "${AIRFLOW_ADMIN_PASSWORD:-admin}" \
  --firstname Focus \
  --lastname Shield \
  --role Admin \
  --email admin@focus-shield.local || true

airflow scheduler &
exec airflow webserver --port 8080
