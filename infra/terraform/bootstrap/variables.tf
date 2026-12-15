variable "aws_region" {
  description = "AWS region hosting the remote Terraform state bucket and FocusShield demo stack (ap-southeast-2 default for APAC Free Plan SCP)."
  type        = string
  default     = "ap-southeast-2"
}

variable "github_repo" {
  description = "GitHub repository in 'owner/repo' format allowed to assume the OIDC deploy role."
  type        = string
  default     = "hungchingliu/focus-shield"
}

variable "github_environment" {
  description = "GitHub Actions Environment name used by deploy-aws.yml."
  type        = string
  default     = "aws-demo"
}

variable "state_bucket_name" {
  description = "Optional explicit S3 bucket name for Terraform remote state. Defaults to focus-shield-tfstate-<account_id>."
  type        = string
  default     = ""
}

variable "existing_github_oidc_provider_arn" {
  description = "Existing GitHub Actions OIDC provider ARN in this AWS account (leave empty to create one)."
  type        = string
  default     = ""
}
