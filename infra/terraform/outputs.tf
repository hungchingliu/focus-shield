output "aws_region" {
  description = "AWS region hosting FocusShield."
  value       = var.aws_region
}

output "s3_bucket_name" {
  description = "Provisioned S3 raw logs bucket name."
  value       = aws_s3_bucket.raw_logs.id
}

output "sqs_queue_name" {
  description = "Provisioned SQS main ingestion queue name."
  value       = aws_sqs_queue.ingest_queue.name
}

output "sqs_queue_url" {
  description = "Provisioned SQS main ingestion queue URL."
  value       = aws_sqs_queue.ingest_queue.url
}

output "sqs_dlq_name" {
  description = "Provisioned SQS dead-letter queue name."
  value       = aws_sqs_queue.ingest_dlq.name
}

output "sqs_dlq_url" {
  description = "Provisioned SQS dead-letter queue URL."
  value       = aws_sqs_queue.ingest_dlq.url
}

output "ec2_instance_id" {
  description = "EC2 Graviton k3s instance ID."
  value       = aws_instance.k3s_node.id
}

output "ec2_public_ip" {
  description = "Public IPv4 address of the EC2 k3s node."
  value       = aws_instance.k3s_node.public_ip
}

output "ssm_connect_command" {
  description = "AWS Systems Manager Session Manager command to open a shell on the k3s host."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.k3s_node.id}"
}

output "web_ui_url" {
  description = "FocusShield React Web UI URL (via Traefik Ingress)."
  value       = "http://${aws_instance.k3s_node.public_ip}/"
}

output "swagger_ui_url" {
  description = "FocusShield FastAPI OpenAPI / Swagger UI URL."
  value       = "http://${aws_instance.k3s_node.public_ip}/docs"
}

output "grafana_url" {
  description = "FocusShield Grafana Operations Dashboard URL."
  value       = "http://${aws_instance.k3s_node.public_ip}/grafana"
}

output "helm_install_command" {
  description = "Run this command inside the EC2 k3s host after cloning the repo."
  value       = "helm upgrade --install focus-shield infra/helm/focus-shield -n focus-shield --create-namespace -f infra/helm/focus-shield/values-aws-demo.yaml --set global.imageRegistry=ghcr.io/${var.ghcr_owner} --set aws.region=${var.aws_region} --set aws.s3Bucket=${aws_s3_bucket.raw_logs.id} --set aws.sqsQueueName=${aws_sqs_queue.ingest_queue.name} --set aws.sqsDlqName=${aws_sqs_queue.ingest_dlq.name}"
}
