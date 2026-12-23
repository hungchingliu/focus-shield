variable "aws_region" {
  description = "AWS region for FocusShield resources (ap-southeast-2 default for APAC Free Plan SCP; us-east-1 for lowest Paid Plan pricing)."
  type        = string
  default     = "ap-southeast-2"
}

variable "environment" {
  description = "Deployment environment label (used in resource tags)."
  type        = string
  default     = "demo"
}

variable "s3_bucket_name" {
  description = "Optional explicit S3 raw log bucket name. Defaults to focus-shield-raw-logs-<aws_account_id> for global uniqueness."
  type        = string
  default     = ""
}

variable "s3_lifecycle_expiration_days" {
  description = "Number of days after which raw/*.jsonl.gz objects automatically expire in S3."
  type        = number
  default     = 30

  validation {
    condition     = var.s3_lifecycle_expiration_days >= 1 && var.s3_lifecycle_expiration_days <= 365
    error_message = "s3_lifecycle_expiration_days must be between 1 and 365."
  }
}

variable "sqs_visibility_timeout_seconds" {
  description = "SQS visibility timeout in seconds for focus-shield-ingest-queue."
  type        = number
  default     = 60
}

variable "sqs_max_receive_count" {
  description = "Maximum delivery attempts before SQS routes a message to focus-shield-ingest-dlq."
  type        = number
  default     = 3
}

variable "instance_type" {
  description = "EC2 instance type for single-node k3s (t4g.large recommended for Paid Plan; m7i-flex.large is 2 vCPU / 8 GiB and eligible on the AWS Free Plan without upgrading)."
  type        = string
  default     = "t4g.large"

  validation {
    condition     = contains(["m7i-flex.large", "c7i-flex.large", "t4g.medium", "t4g.large", "t4g.xlarge"], var.instance_type)
    error_message = "instance_type must be one of: m7i-flex.large, c7i-flex.large, t4g.medium, t4g.large, t4g.xlarge."
  }
}

variable "root_volume_size_gb" {
  description = "Encrypted gp3 EBS root volume size (GiB) for EC2 k3s node & local-path PVCs."
  type        = number
  default     = 30
}

variable "admin_cidr" {
  description = "Optional IPv4 CIDR allowed to reach HTTP (:80) and optional SSH (:22). Leave empty (default) for zero-ingress enterprise access via AWS SSM Port Forwarding."
  type        = string
  default     = ""

  validation {
    condition     = var.admin_cidr == "" || can(cidrhost(var.admin_cidr, 0))
    error_message = "admin_cidr must be empty (zero-ingress SSM Port Forwarding) or a valid IPv4 CIDR block (e.g. 203.0.113.10/32)."
  }
}

variable "ssh_key_name" {
  description = "Optional EC2 SSH key pair name. Leave empty to use AWS SSM Session Manager without opening port 22."
  type        = string
  default     = ""
}

variable "enable_budget" {
  description = "Create a Terraform-managed monthly AWS Budget (set false on AWS Free Plan if IAM Billing access is not enabled and you manage your budget in the Root console)."
  type        = bool
  default     = true
}

variable "budget_limit_usd" {
  description = "Monthly AWS cost budget cap in USD."
  type        = number
  default     = 5
}

variable "budget_alert_email" {
  description = "Email address for 80% actual / 100% forecasted AWS Budget alerts (leave empty to create budget without email subscribers)."
  type        = string
  default     = ""
}

variable "enable_github_oidc" {
  description = "Create a least-privilege IAM role assumable by GitHub Actions via OIDC."
  type        = bool
  default     = false
}

variable "github_repo" {
  description = "GitHub repository in 'owner/repo' format (required when enable_github_oidc is true)."
  type        = string
  default     = ""
}

variable "existing_github_oidc_provider_arn" {
  description = "Existing GitHub Actions OIDC provider ARN in this AWS account (leave empty to create one when enable_github_oidc is true)."
  type        = string
  default     = ""
}

variable "ghcr_owner" {
  description = "GitHub username or organization hosting ghcr.io/<owner>/focus-shield-* images (used in helm_install_command output)."
  type        = string
  default     = "hungchingliu"
}

variable "enable_collector_s3_iam" {
  description = "Create a least-privilege write-only IAM user/policy allowing local macOS/Chrome edge collectors to s3:PutObject into raw/macos-window/* and raw/browser-ext/* ($0/mo Cold Path even when EC2 is off)."
  type        = bool
  default     = false
}
