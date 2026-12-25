# AgentCore comparison (ADR 017): one VPC, two boxes, a registry, an issuer bucket and the roles.
# The runtime itself is made by scripts/agentcore.py. Lives for hours; synthetic data only.
terraform {
  required_version = "~> 1.13.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.20.0"
    }
  }
}

provider "aws" {
  region = local.region
  default_tags {
    tags = { project = "pap", burst = "true", expires_on = var.expires_on }
  }
}

variable "expires_on" {
  type = string
}

variable "alert_email" {
  type = string
}

variable "budget_usd" {
  type    = number
  default = 5
}

variable "instance_type" {
  description = "Both boxes. 2 vCPU and 8 GB, the size of a default AgentCore session."
  type        = string
  default     = "m7i.large"
}

data "aws_caller_identity" "me" {}

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

# AgentCore refuses subnets in the other us-east-1 zones.
data "aws_availability_zones" "ok" {
  state = "available"
  filter {
    name   = "zone-id"
    values = ["use1-az1", "use1-az2", "use1-az4"]
  }
}

locals {
  region = "us-east-1"
  name   = "pap-agentcore"
  zones  = slice(data.aws_availability_zones.ok.names, 0, 2)
}

# ---------------- network ----------------
resource "aws_vpc" "this" {
  cidr_block           = "10.60.0.0/16"
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
}

# The boxes: outbound internet to pull images, nothing inbound.
resource "aws_subnet" "boxes" {
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.60.0.0/24"
  availability_zone = local.zones[0]
}

resource "aws_route_table" "boxes" {
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this.id
  }
}

resource "aws_route_table_association" "boxes" {
  subnet_id      = aws_subnet.boxes.id
  route_table_id = aws_route_table.boxes.id
}

# The agent sessions: no route to the internet at all, so no NAT gateway either.
resource "aws_subnet" "agent" {
  count             = 2
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.60.${count.index + 10}.0/24"
  availability_zone = local.zones[count.index]
}

resource "aws_route_table" "agent" {
  vpc_id = aws_vpc.this.id
}

resource "aws_route_table_association" "agent" {
  count          = 2
  subnet_id      = aws_subnet.agent[count.index].id
  route_table_id = aws_route_table.agent.id
}

resource "aws_vpc_endpoint" "s3" { # image layers and the issuer documents; free
  vpc_id          = aws_vpc.this.id
  service_name    = "com.amazonaws.${local.region}.s3"
  route_table_ids = [aws_route_table.agent.id]
}

resource "aws_vpc_endpoint" "aws" {
  for_each            = toset(["ecr.api", "ecr.dkr", "logs"])
  vpc_id              = aws_vpc.this.id
  service_name        = "com.amazonaws.${local.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [aws_subnet.agent[0].id] # one zone is enough for a day
  security_group_ids  = [aws_security_group.this.id]
}

# Egress anywhere: the boxes pull images from public registries.
#trivy:ignore:AVD-AWS-0104
resource "aws_security_group" "this" {
  name        = local.name
  description = "Members talk to each other; nothing comes in from outside"
  vpc_id      = aws_vpc.this.id
  ingress {
    description = "members only"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    self        = true
  }
  egress {
    description = "registries, SSM and AgentCore"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------------- registry, and a bucket for the issuer documents, scripts and results ----------------
resource "aws_ecr_repository" "agent" {
  name                 = "${local.name}/agent"
  force_delete         = true
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

# SSE-S3, not a customer key: the public issuer documents could not be read with KMS.
#trivy:ignore:AVD-AWS-0132
resource "aws_s3_bucket" "this" {
  bucket_prefix = "${local.name}-"
  force_destroy = true
}

# AgentCore reads the token issuer's discovery document over public HTTPS. Only /.well-known/ is
# public, and it holds a public key.
#trivy:ignore:AVD-AWS-0087
#trivy:ignore:AVD-AWS-0093
resource "aws_s3_bucket_public_access_block" "this" {
  bucket                  = aws_s3_bucket.this.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = false
  restrict_public_buckets = false
}

resource "aws_s3_bucket_policy" "issuer" {
  bucket     = aws_s3_bucket.this.id
  depends_on = [aws_s3_bucket_public_access_block.this]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.this.arn}/.well-known/*"
    }]
  })
}

# ---------------- roles ----------------
resource "aws_iam_role" "runtime" {
  name = "${local.name}-runtime"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "bedrock-agentcore.amazonaws.com" }
      Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.me.account_id } }
    }]
  })
}

# Pull its image and write its logs. The agent calls no AWS API.
resource "aws_iam_role_policy" "runtime" {
  role = aws_iam_role.runtime.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
        Resource = aws_ecr_repository.agent.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:DescribeLogGroups"]
        Resource = "arn:aws:logs:${local.region}:${data.aws_caller_identity.me.account_id}:log-group:*"
      },
    ]
  })
}

resource "aws_iam_role" "box" {
  name = "${local.name}-box"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "box" {
  for_each   = toset(["AmazonSSMManagedInstanceCore", "AmazonEC2ContainerRegistryReadOnly"])
  role       = aws_iam_role.box.name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

resource "aws_iam_role_policy" "box" {
  role = aws_iam_role.box.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.this.arn}/*" },
      { Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.this.arn },
    ]
  })
}

resource "aws_iam_instance_profile" "box" {
  name = "${local.name}-box"
  role = aws_iam_role.box.name
}

# ---------------- the boxes ----------------
resource "aws_instance" "box" {
  for_each                    = toset(["deps", "agent"])
  ami                         = data.aws_ssm_parameter.al2023.value
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.boxes.id
  associate_public_ip_address = true # outbound only: the security group lets nothing in
  iam_instance_profile        = aws_iam_instance_profile.box.name
  vpc_security_group_ids      = [aws_security_group.this.id]

  instance_initiated_shutdown_behavior = "terminate"

  metadata_options {
    http_tokens = "required"
  }

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
    encrypted   = true
  }

  # Dead man's switch: powers off, and so terminates, after 5 hours.
  user_data = <<-EOT
    #!/bin/bash
    set -euo pipefail
    shutdown -h +300
    dnf install -y docker
    systemctl enable --now docker
    mkdir -p /opt/pap
    touch /opt/pap/ready
  EOT

  tags       = { Name = "${local.name}-${each.key}" }
  depends_on = [aws_route_table_association.boxes]
}

# ---------------- cost guard ----------------
resource "aws_budgets_budget" "this" {
  name         = "${local.name}-budget"
  budget_type  = "COST"
  limit_amount = tostring(var.budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = [50, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alert_email]
    }
  }
}

output "ecr" {
  value = aws_ecr_repository.agent.repository_url
}

output "bucket" {
  value = aws_s3_bucket.this.id
}

output "issuer" {
  value = "https://${aws_s3_bucket.this.bucket_regional_domain_name}"
}

output "role_arn" {
  value      = aws_iam_role.runtime.arn
  depends_on = [aws_iam_role_policy.runtime]
}

output "subnets" {
  value = join(",", aws_subnet.agent[*].id)
}

output "security_group" {
  value = aws_security_group.this.id
}

output "deps_id" {
  value = aws_instance.box["deps"].id
}

output "deps_ip" {
  value = aws_instance.box["deps"].private_ip
}

output "agent_id" {
  value = aws_instance.box["agent"].id
}

output "agent_ip" {
  value = aws_instance.box["agent"].private_ip
}
