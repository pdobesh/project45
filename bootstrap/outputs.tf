output "role_arn" {
  description = "ARN of the triage role."
  value       = aws_iam_role.triage.arn
}

output "model_arn" {
  description = "The only resource the role may invoke."
  value       = local.model_arn
}

output "aws_config_snippet" {
  description = "Add this block to ~/.aws/config (owner): terraform output -raw aws_config_snippet"
  value = join("\n", compact([
    "[profile ${var.role_name}]",
    "role_arn = ${aws_iam_role.triage.arn}",
    "source_profile = ${var.source_profile}",
    "region = ${var.region}",
    "output = json",
    var.aws_config_ca_bundle == "" ? "" : "ca_bundle = ${var.aws_config_ca_bundle}",
  ]))
}
