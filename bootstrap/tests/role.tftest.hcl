# Runs with a mocked provider: no AWS credentials, no network calls to AWS. CI runs it on every PR.

mock_provider "aws" {}

variables {
  reader_principal_arns = ["arn:aws:iam::111122223333:user/reader"]
}

run "permission_is_one_action_on_one_model" {
  command = plan

  assert {
    condition     = length(jsondecode(aws_iam_role_policy.invoke_one_model.policy).Statement) == 1
    error_message = "The permission policy must have exactly one statement."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.invoke_one_model.policy).Statement[0].Effect == "Allow"
    error_message = "The statement must be an Allow."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.invoke_one_model.policy).Statement[0].Action == "bedrock:InvokeModel"
    error_message = "The only action must be bedrock:InvokeModel."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.invoke_one_model.policy).Statement[0].Resource == "arn:aws:bedrock:eu-north-1::foundation-model/amazon.nova-lite-v1:0"
    error_message = "The only resource must be Nova Lite in eu-north-1."
  }
  assert {
    condition = length(setsubtract(
      keys(jsondecode(aws_iam_role_policy.invoke_one_model.policy).Statement[0]),
      ["Sid", "Effect", "Action", "Resource"]
    )) == 0
    error_message = "No NotAction, NotResource or Condition keys in the statement."
  }
}

run "no_other_policies_can_stay_on_the_role" {
  command = plan

  assert {
    condition     = length(aws_iam_role_policy_attachments_exclusive.triage.policy_arns) == 0
    error_message = "No managed policy may be attached."
  }
  assert {
    condition     = length(aws_iam_role_policies_exclusive.triage.policy_names) == 1 && contains(aws_iam_role_policies_exclusive.triage.policy_names, "invoke-one-model")
    error_message = "The only inline policy must be invoke-one-model."
  }
}

run "trust_is_only_the_listed_principals" {
  command = plan

  assert {
    condition     = length(jsondecode(aws_iam_role.triage.assume_role_policy).Statement) == 1
    error_message = "The trust policy must have exactly one statement."
  }
  assert {
    condition     = jsonencode(jsondecode(aws_iam_role.triage.assume_role_policy).Statement[0].Principal) == jsonencode({ AWS = ["arn:aws:iam::111122223333:user/reader"] })
    error_message = "The trust policy must name exactly the principals from reader_principal_arns."
  }
  assert {
    condition     = jsondecode(aws_iam_role.triage.assume_role_policy).Statement[0].Action == "sts:AssumeRole"
    error_message = "The trust policy may only allow sts:AssumeRole."
  }
  assert {
    condition     = aws_iam_role.triage.max_session_duration == 3600
    error_message = "Sessions last at most one hour."
  }
}

run "rejects_account_root" {
  command = plan
  variables {
    reader_principal_arns = ["arn:aws:iam::111122223333:root"]
  }
  expect_failures = [var.reader_principal_arns]
}

run "rejects_wildcard_principal" {
  command = plan
  variables {
    reader_principal_arns = ["*"]
  }
  expect_failures = [var.reader_principal_arns]
}

run "rejects_empty_principal_list" {
  command = plan
  variables {
    reader_principal_arns = []
  }
  expect_failures = [var.reader_principal_arns]
}

run "rejects_wildcard_model" {
  command = plan
  variables {
    model_id = "amazon.*"
  }
  expect_failures = [var.model_id]
}

run "rejects_inference_profile_id" {
  command = plan
  variables {
    model_id = "eu.amazon.nova-lite-v1:0"
  }
  expect_failures = [var.model_id]
}
