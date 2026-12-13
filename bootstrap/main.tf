# One-time bootstrap for Brief 5, applied locally by the owner with admin credentials.
# Creates exactly one thing: the IAM role rl-triage, which may call bedrock:InvokeModel on one
# foundation model in one region and nothing else. The Converse API is authorised by that action.
# Its state stays local (gitignored). Losing it is not fatal: the role can be imported.

locals {
  partition   = "aws"
  model_arn   = "arn:${local.partition}:bedrock:${var.region}::foundation-model/${var.model_id}"
  policy_name = "invoke-one-model"
}

resource "aws_iam_role" "triage" {
  name                 = var.role_name
  description          = "Brief 5 triage agent: bedrock:InvokeModel on one model, nothing else."
  max_session_duration = 3600

  # Trusted like rl-plan: only the identities the owner lists. The variable's validation
  # rejects account roots and wildcards.
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "OwnerIdentities"
      Effect    = "Allow"
      Principal = { AWS = var.reader_principal_arns }
      Action    = "sts:AssumeRole"
    }]
  })
}

# jsonencode instead of aws_iam_policy_document: the value is known at plan time, so the
# tests in tests/ can assert on it with a mocked provider and no AWS credentials.
resource "aws_iam_role_policy" "invoke_one_model" {
  name = local.policy_name
  role = aws_iam_role.triage.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "InvokeOneModel"
      Effect   = "Allow"
      Action   = "bedrock:InvokeModel"
      Resource = local.model_arn
    }]
  })
}

# Keep it that way: Terraform removes any inline policy or managed policy attachment that is
# added to the role outside this file.
resource "aws_iam_role_policies_exclusive" "triage" {
  role_name    = aws_iam_role.triage.name
  policy_names = [aws_iam_role_policy.invoke_one_model.name]
}

resource "aws_iam_role_policy_attachments_exclusive" "triage" {
  role_name   = aws_iam_role.triage.name
  policy_arns = []
}
