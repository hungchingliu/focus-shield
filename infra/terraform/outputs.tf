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

output "ingress_mode" {
  description = "Active access mode: ssm-port-forward (zero public inbound ports) or public-http."
  value       = var.admin_cidr == "" ? "ssm-port-forward" : "public-http"
}

output "ssm_connect_command" {
  description = "AWS Systems Manager Session Manager command to open a shell on the k3s host."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.k3s_node.id}"
}

output "ssm_port_forward_command" {
  description = "App Plane SSM Port Forwarding command: tunnels http://localhost:8080 -> EC2 Traefik :80 (React UI + /v1/*)."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.k3s_node.id} --document-name AWS-StartPortForwardingSession --parameters '{\"portNumber\":[\"80\"],\"localPortNumber\":[\"8080\"]}'"
}

output "ssm_airflow_port_forward_command" {
  description = "Ops Plane SSM Port Forwarding command: tunnels http://localhost:8081 -> EC2 Airflow NodePort :30080 (never on :80)."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.k3s_node.id} --document-name AWS-StartPortForwardingSession --parameters '{\"portNumber\":[\"30080\"],\"localPortNumber\":[\"8081\"]}'"
}

output "ssm_grafana_port_forward_command" {
  description = "Ops Plane SSM Port Forwarding command: tunnels http://localhost:3001 -> EC2 Grafana NodePort :30030 (never on :80)."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.k3s_node.id} --document-name AWS-StartPortForwardingSession --parameters '{\"portNumber\":[\"30030\"],\"localPortNumber\":[\"3001\"]}'"
}

output "ssm_api_docs_port_forward_command" {
  description = "Dev/Ops Plane SSM Port Forwarding command: tunnels http://localhost:8000 -> EC2 FastAPI NodePort :30088 (/docs, /openapi.json, /metrics)."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.k3s_node.id} --document-name AWS-StartPortForwardingSession --parameters '{\"portNumber\":[\"30088\"],\"localPortNumber\":[\"8000\"]}'"
}

output "web_ui_url" {
  description = "App Plane: FocusShield React Web UI URL (via SSM Port Forwarding or optional public Traefik Ingress)."
  value       = var.admin_cidr == "" ? "http://localhost:8080/" : "http://${aws_instance.k3s_node.public_ip}/"
}

output "swagger_ui_url" {
  description = "Ops/Dev Plane: FocusShield FastAPI OpenAPI / Swagger UI URL (isolated NodePort :30088 via SSM tunnel)."
  value       = "http://localhost:8000/docs"
}

output "grafana_url" {
  description = "Ops Plane: FocusShield Grafana Operations Dashboard URL (isolated NodePort :30030 via SSM tunnel)."
  value       = "http://localhost:3001/"
}

output "helm_install_command" {
  description = "Run this command inside the EC2 k3s host after cloning the repo."
  value       = "helm upgrade --install focus-shield infra/helm/focus-shield -n focus-shield --create-namespace -f infra/helm/focus-shield/values-aws-demo.yaml --set global.imageRegistry=ghcr.io/${var.ghcr_owner} --set aws.region=${var.aws_region} --set aws.s3Bucket=${aws_s3_bucket.raw_logs.id} --set aws.sqsQueueName=${aws_sqs_queue.ingest_queue.name} --set aws.sqsDlqName=${aws_sqs_queue.ingest_dlq.name}"
}

output "edge_collector_iam_user_arn" {
  description = "Optional write-only IAM user ARN for local macOS/Chrome edge collectors (create access key out-of-band; never stored in Terraform state)."
  value       = var.enable_collector_s3_iam ? aws_iam_user.edge_collector[0].arn : ""
}
