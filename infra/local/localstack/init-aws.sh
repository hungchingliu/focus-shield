#!/usr/bin/env bash
set -euo pipefail

export AWS_DEFAULT_REGION="us-east-1"

BUCKET="focus-shield-raw-logs"
MAIN_QUEUE="focus-shield-ingest-queue"
DLQ_NAME="focus-shield-ingest-dlq"

echo "[init-aws] Creating SQS DLQ: ${DLQ_NAME}"
DLQ_URL=$(awslocal sqs create-queue --queue-name "${DLQ_NAME}" --query 'QueueUrl' --output text)
DLQ_ARN=$(awslocal sqs get-queue-attributes \
  --queue-url "${DLQ_URL}" \
  --attribute-names QueueArn \
  --query 'Attributes.QueueArn' \
  --output text)

SQS_VISIBILITY_TIMEOUT="${SQS_VISIBILITY_TIMEOUT:-5}"

ATTRIBUTES_JSON=$(cat <<EOF
{
  "VisibilityTimeout": "${SQS_VISIBILITY_TIMEOUT}",
  "RedrivePolicy": "{\"deadLetterTargetArn\":\"${DLQ_ARN}\",\"maxReceiveCount\":\"3\"}"
}
EOF
)

echo "[init-aws] Creating SQS main queue: ${MAIN_QUEUE}"
MAIN_QUEUE_URL=$(awslocal sqs create-queue \
  --queue-name "${MAIN_QUEUE}" \
  --attributes "${ATTRIBUTES_JSON}" \
  --query 'QueueUrl' \
  --output text)
MAIN_QUEUE_ARN=$(awslocal sqs get-queue-attributes \
  --queue-url "${MAIN_QUEUE_URL}" \
  --attribute-names QueueArn \
  --query 'Attributes.QueueArn' \
  --output text)

echo "[init-aws] Creating S3 bucket: ${BUCKET}"
awslocal s3api create-bucket --bucket "${BUCKET}" >/dev/null 2>&1 || true

echo "[init-aws] Configuring S3 -> SQS ObjectCreated notification"
NOTIFICATION_CFG=$(cat <<EOF
{
  "QueueConfigurations": [
    {
      "Id": "focus-shield-raw-ingest",
      "QueueArn": "${MAIN_QUEUE_ARN}",
      "Events": ["s3:ObjectCreated:*"],
      "Filter": {
        "Key": {
          "FilterRules": [
            {"Name": "prefix", "Value": "raw/"},
            {"Name": "suffix", "Value": ".jsonl.gz"}
          ]
        }
      }
    }
  ]
}
EOF
)

awslocal s3api put-bucket-notification-configuration \
  --bucket "${BUCKET}" \
  --notification-configuration "${NOTIFICATION_CFG}"

echo "[init-aws] LocalStack S3 + SQS + DLQ initialization complete."
