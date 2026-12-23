locals {
  account_id = data.aws_caller_identity.current.account_id
  repo_parts = split("/", var.github_repo)
  repo_owner = local.repo_parts[0]
  repo_name  = local.repo_parts[1]
  resolved_state_bucket = (
    var.state_bucket_name != ""
    ? var.state_bucket_name
    : "focus-shield-tfstate-${local.account_id}"
  )
}

# 1. Permanent $0/mo S3 bucket for Terraform remote state + native S3 lockfiles (.tflock).
resource "aws_s3_bucket" "tfstate" {
  bucket = local.resolved_state_bucket
}

resource "aws_s3_bucket_public_access_block" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  rule {
    id     = "cleanup-old-state-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }
}

# 2. Keyless GitHub Actions OIDC Provider & Scoped Deploy Role.
resource "aws_iam_openid_connect_provider" "github" {
  count = var.existing_github_oidc_provider_arn == "" ? 1 : 0

  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  thumbprint_list = [
    "6938fd4d98bab03faadb97b34396831e3780aea1",
    "1c58a3a8518e8759bf075b76b750d4f2df264fcd",
  ]
}

locals {
  oidc_provider_arn = (
    var.existing_github_oidc_provider_arn != ""
    ? var.existing_github_oidc_provider_arn
    : aws_iam_openid_connect_provider.github[0].arn
  )
}

data "aws_iam_policy_document" "github_deploy_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringLike"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "repo:${local.repo_owner}/${local.repo_name}:environment:${var.github_environment}",
        "repo:${local.repo_owner}@*/${local.repo_name}@*:environment:${var.github_environment}",
        "repo:${local.repo_owner}/${local.repo_name}:ref:refs/heads/main",
        "repo:${local.repo_owner}@*/${local.repo_name}@*:ref:refs/heads/main",
        "repo:${local.repo_owner}/${local.repo_name}:ref:refs/tags/v*",
        "repo:${local.repo_owner}@*/${local.repo_name}@*:ref:refs/tags/v*",
      ]
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  name               = "focus-shield-github-deploy-role"
  assume_role_policy = data.aws_iam_policy_document.github_deploy_assume.json
}

data "aws_iam_policy_document" "github_deploy_permissions" {
  statement {
    sid    = "TerraformRemoteStateAccess"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
    ]
    resources = [
      aws_s3_bucket.tfstate.arn,
      "${aws_s3_bucket.tfstate.arn}/*",
    ]
  }

  statement {
    sid     = "ManageFocusShieldRawLogsBucket"
    effect  = "Allow"
    actions = ["s3:*"]
    resources = [
      "arn:aws:s3:::focus-shield-raw-logs*",
      "arn:aws:s3:::focus-shield-raw-logs*/*",
    ]
  }

  statement {
    sid     = "ManageFocusShieldSqsQueues"
    effect  = "Allow"
    actions = ["sqs:*"]
    resources = [
      "arn:aws:sqs:${var.aws_region}:${local.account_id}:focus-shield-*",
    ]
  }

  statement {
    sid    = "ManageFocusShieldIamRoles"
    effect = "Allow"
    actions = [
      "iam:CreateRole",
      "iam:DeleteRole",
      "iam:GetRole",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:PutRolePolicy",
      "iam:GetRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:AttachRolePolicy",
      "iam:DetachRolePolicy",
      "iam:TagRole",
      "iam:CreateInstanceProfile",
      "iam:DeleteInstanceProfile",
      "iam:GetInstanceProfile",
      "iam:AddRoleToInstanceProfile",
      "iam:RemoveRoleFromInstanceProfile",
      "iam:TagInstanceProfile",
    ]
    resources = [
      "arn:aws:iam::${local.account_id}:role/focus-shield-*",
      "arn:aws:iam::${local.account_id}:instance-profile/focus-shield-*",
    ]
  }

  statement {
    sid       = "PassK3sNodeRoleToEc2"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/focus-shield-k3s-node-role"]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ec2.amazonaws.com"]
    }
  }

  statement {
    sid    = "ManageEc2AndNetworking"
    effect = "Allow"
    actions = [
      "ec2:*",
      "sts:GetCallerIdentity",
    ]
    resources = ["*"]
  }

  statement {
    sid    = "DeployHelmViaSsm"
    effect = "Allow"
    actions = [
      "ssm:DescribeInstanceInformation",
      "ssm:SendCommand",
      "ssm:GetCommandInvocation",
      "ssm:ListCommandInvocations",
    ]
    resources = ["*"]
  }

  statement {
    sid    = "ManageOptionalBudgets"
    effect = "Allow"
    actions = [
      "budgets:ViewBudget",
      "budgets:ModifyBudget",
      "budgets:CreateBudgetAction",
      "budgets:DescribeBudget*",
      "budgets:ListTagsForResource",
      "budgets:TagResource",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "github_deploy" {
  name   = "focus-shield-github-deploy-policy"
  role   = aws_iam_role.github_deploy.id
  policy = data.aws_iam_policy_document.github_deploy_permissions.json
}
