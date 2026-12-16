data "aws_vpc" "default" {
  default = true
}

data "aws_ec2_instance_type_offerings" "selected" {
  filter {
    name   = "instance-type"
    values = [var.instance_type]
  }

  location_type = "availability-zone"
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }

  filter {
    name   = "availability-zone"
    values = data.aws_ec2_instance_type_offerings.selected.locations
  }
}

locals {
  is_arm64        = startswith(var.instance_type, "t4g.")
  ubuntu_ami_arch = local.is_arm64 ? "arm64" : "amd64"
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-${local.ubuntu_ami_arch}-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_security_group" "k3s_node" {
  name        = "focus-shield-k3s-sg"
  description = "Security group for single-node FocusShield k3s Graviton demo host."
  vpc_id      = data.aws_vpc.default.id

  dynamic "ingress" {
    for_each = var.admin_cidr != "" ? [1] : []
    content {
      description = "Optional Traefik HTTP ingress when admin_cidr is explicitly set"
      from_port   = 80
      to_port     = 80
      protocol    = "tcp"
      cidr_blocks = [var.admin_cidr]
    }
  }

  dynamic "ingress" {
    for_each = var.ssh_key_name != "" && var.admin_cidr != "" ? [1] : []
    content {
      description = "Optional SSH access when both ssh_key_name and admin_cidr are provided"
      from_port   = 22
      to_port     = 22
      protocol    = "tcp"
      cidr_blocks = [var.admin_cidr]
    }
  }

  egress {
    description = "Allow all outbound traffic (AWS S3/SQS/SSM, GHCR pulls, package installs, DNS/NTP)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "k3s_node" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnets.default.ids[0]
  vpc_security_group_ids      = [aws_security_group.k3s_node.id]
  iam_instance_profile        = aws_iam_instance_profile.k3s_node.name
  key_name                    = var.ssh_key_name != "" ? var.ssh_key_name : null
  associate_public_ip_address = true

  # hop_limit = 2 is required so k3s pods (1 network hop behind host) can authenticate via IMDSv2.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = var.root_volume_size_gb
    encrypted   = true
  }

  user_data = templatefile("${path.module}/templates/k3s_userdata.sh.tftpl", {
    aws_region     = var.aws_region
    s3_bucket      = aws_s3_bucket.raw_logs.id
    sqs_queue_name = aws_sqs_queue.ingest_queue.name
    sqs_dlq_name   = aws_sqs_queue.ingest_dlq.name
  })

  tags = {
    Name = "focus-shield-k3s-node"
  }

  depends_on = [
    aws_iam_role_policy_attachment.k3s_ssm,
    aws_iam_role_policy.k3s_datahub_access,
  ]
}
