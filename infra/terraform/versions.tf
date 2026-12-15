terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }

  # For solo/ephemeral demos, local state keeps AWS spend at $0 after destroy.
  # For shared team environments, uncomment and configure an S3 backend:
  # backend "s3" {
  #   bucket       = "focus-shield-terraform-state-<account-id>"
  #   key          = "demo/terraform.tfstate"
  #   region       = "us-east-1"
  #   encrypt      = true
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "focus-shield"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}
