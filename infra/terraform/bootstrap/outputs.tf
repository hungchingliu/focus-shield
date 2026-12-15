output "tf_state_bucket" {
  description = "Set this as GitHub Environment variable TF_STATE_BUCKET in the aws-demo environment."
  value       = aws_s3_bucket.tfstate.id
}

output "aws_deploy_role_arn" {
  description = "Set this as GitHub Environment variable AWS_DEPLOY_ROLE_ARN in the aws-demo environment."
  value       = aws_iam_role.github_deploy.arn
}

output "github_environment_setup" {
  description = "Quick summary of the GitHub Repository variables and aws-demo approval gate to configure."
  value       = <<-EOT
    1. GitHub Repo -> Settings -> Secrets and variables -> Actions -> Variables (Repository variables):
      AWS_DEPLOY_ROLE_ARN = ${aws_iam_role.github_deploy.arn}
      TF_STATE_BUCKET     = ${aws_s3_bucket.tfstate.id}
      ADMIN_CIDR          = <YOUR_PUBLIC_IP>/32
    2. GitHub Repo -> Settings -> Environments -> aws-demo -> Enable Required reviewers.
  EOT
}
