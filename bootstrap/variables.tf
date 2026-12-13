variable "reader_principal_arns" {
  description = "IAM users or roles that may assume the triage role: the owner's local identities, as for rl-plan in earlier briefs."
  type        = list(string)

  validation {
    condition     = length(var.reader_principal_arns) > 0
    error_message = "Give at least one principal ARN."
  }

  validation {
    condition = alltrue([
      for arn in var.reader_principal_arns :
      can(regex("^arn:aws:iam::[0-9]{12}:(user|role)/[A-Za-z0-9+=,.@_/-]+$", arn))
    ])
    error_message = "Each entry must be the ARN of one IAM user or role. Account roots (:root) and wildcards are not allowed."
  }
}

variable "region" {
  description = "Region of the model. The permission is pinned to this region."
  type        = string
  default     = "eu-north-1"

  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]$", var.region))
    error_message = "Region must look like eu-north-1."
  }
}

variable "model_id" {
  description = "The one foundation model the role may invoke (on-demand, not an inference profile)."
  type        = string
  default     = "amazon.nova-lite-v1:0"

  validation {
    # Exactly one dot (provider.model): rejects geo profile IDs such as eu.amazon.nova-lite-v1:0.
    condition     = can(regex("^[a-z0-9-]+\\.[A-Za-z0-9:-]+$", var.model_id))
    error_message = "Model ID must be a single foundation model ID such as amazon.nova-lite-v1:0, without wildcards or a geo prefix."
  }
}

variable "role_name" {
  description = "Name of the triage role and of the AWS CLI profile in the printed config snippet."
  type        = string
  default     = "rl-triage"
}

variable "project" {
  description = "Value of the Project tag."
  type        = string
  default     = "project45"
}

variable "source_profile" {
  description = "AWS CLI profile whose credentials assume the role (written into the printed config snippet)."
  type        = string
  default     = "default"
}

variable "aws_config_ca_bundle" {
  description = "Optional ca_bundle path written into the printed config snippet (needed behind a TLS-inspecting proxy). Keep it in the gitignored terraform.tfvars."
  type        = string
  default     = ""
}
