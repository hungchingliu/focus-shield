data "aws_iam_policy_document" "ec2_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "k3s_node" {
  name               = "focus-shield-k3s-node-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume_role.json
}

data "aws_iam_policy_document" "k3s_datahub_access" {
  statement {
    sid    = "AllowRawBucketObjectReadWrite"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
    ]
    resources = ["${aws_s3_bucket.raw_logs.arn}/*"]
  }

  statement {
    sid       = "AllowRawBucketList"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.raw_logs.arn]
  }

  statement {
    sid    = "AllowIngestSqsConsumeAndMetrics"
    effect = "Allow"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:GetQueueUrl",
      "sqs:GetQueueAttributes",
    ]
    resources = [
      aws_sqs_queue.ingest_queue.arn,
      aws_sqs_queue.ingest_dlq.arn,
    ]
  }
}

resource "aws_iam_role_policy" "k3s_datahub_access" {
  name   = "focus-shield-k3s-datahub-policy"
  role   = aws_iam_role.k3s_node.id
  policy = data.aws_iam_policy_document.k3s_datahub_access.json
}

resource "aws_iam_role_policy_attachment" "k3s_ssm" {
  role       = aws_iam_role.k3s_node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "k3s_node" {
  name = "focus-shield-k3s-node-profile"
  role = aws_iam_role.k3s_node.name
}

# Optional GitHub Actions OIDC Provider + Role for keyless CI/CD deployments.
resource "aws_iam_openid_connect_provider" "github" {
  count = var.enable_github_oidc && var.existing_github_oidc_provider_arn == "" ? 1 : 0

  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  thumbprint_list = [
    "6938fd4d98bab03faadb97b34396831e3780aea1",
    "1c58a3a8518e8759bf075b76b750d4f2df264fcd",
  ]
}

locals {
  github_oidc_provider_arn = (
    var.existing_github_oidc_provider_arn != ""
    ? var.existing_github_oidc_provider_arn
    : (length(aws_iam_openid_connect_provider.github) > 0 ? aws_iam_openid_connect_provider.github[0].arn : "")
  )
}

data "aws_iam_policy_document" "github_actions_assume" {
  count = var.enable_github_oidc ? 1 : 0

  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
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
        "repo:${var.github_repo}:ref:refs/heads/main",
        "repo:${replace(var.github_repo, "/", "@*/")}@*:ref:refs/heads/main",
        "repo:${var.github_repo}:ref:refs/tags/v*",
        "repo:${replace(var.github_repo, "/", "@*/")}@*:ref:refs/tags/v*",
      ]
    }
  }
}

resource "aws_iam_role" "github_actions" {
  count = var.enable_github_oidc ? 1 : 0

  name               = "focus-shield-github-actions-role"
  assume_role_policy = data.aws_iam_policy_document.github_actions_assume[0].json
}

# Opt-in write-only IAM identity for personal macOS/Chrome Edge Collectors (Cold Path S3 fallback).
# Grants s3:PutObject ONLY under raw/macos-window/* and raw/browser-ext/* (no read, list, or delete).
resource "aws_iam_user" "edge_collector" {
  count = var.enable_collector_s3_iam ? 1 : 0

  name = "focus-shield-edge-collector"
}

data "aws_iam_policy_document" "edge_collector_s3_write_only" {
  count = var.enable_collector_s3_iam ? 1 : 0

  statement {
    sid     = "AllowEdgeCollectorWriteOnlyRawLogs"
    effect  = "Allow"
    actions = ["s3:PutObject"]
    resources = [
      "${aws_s3_bucket.raw_logs.arn}/raw/macos-window/*",
      "${aws_s3_bucket.raw_logs.arn}/raw/browser-ext/*",
      "${aws_s3_bucket.raw_logs.arn}/raw/ios-screentime/*",
    ]
  }
}

resource "aws_iam_user_policy" "edge_collector_s3_write_only" {
  count = var.enable_collector_s3_iam ? 1 : 0

  name   = "focus-shield-edge-collector-s3-write-only"
  user   = aws_iam_user.edge_collector[0].name
  policy = data.aws_iam_policy_document.edge_collector_s3_write_only[0].json
}
