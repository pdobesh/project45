<#
.SYNOPSIS
  Proves that the triage role can do exactly one thing: bedrock:InvokeModel on one model.

.DESCRIPTION
  Run by the owner after terraform apply. The calling profile needs iam:GetRole, iam:GetRolePolicy,
  iam:ListRolePolicies, iam:ListAttachedRolePolicies and iam:SimulatePrincipalPolicy.
  Reads the role from IAM (not from Terraform), so it also catches changes made outside Terraform.
  Exit code 0: every check passed. Exit code 1: at least one check failed.

.EXAMPLE
  .\verify.ps1
  .\verify.ps1 -AwsProfile tf-admin
#>
param(
    [string]$AwsProfile = "default",
    [string]$RoleName = "rl-triage",
    [string]$Region = "eu-north-1",
    [string]$ModelId = "amazon.nova-lite-v1:0",
    [string]$PolicyName = "invoke-one-model"
)

$ErrorActionPreference = "Stop"
$script:failures = 0

function Invoke-AwsJson {
    param([string[]]$AwsArgs)
    $raw = & aws @AwsArgs --profile $AwsProfile --output json
    if ($LASTEXITCODE -ne 0) {
        throw "aws $($AwsArgs -join ' ') failed with exit code $LASTEXITCODE (see the error above)"
    }
    return ($raw | Out-String | ConvertFrom-Json)
}

function Write-Check {
    param([string]$Name, [bool]$Ok, [string]$Detail = "")
    if ($Ok) {
        Write-Host ("PASS  " + $Name)
    } else {
        $script:failures++
        Write-Host ("FAIL  " + $Name + "  " + $Detail) -ForegroundColor Red
    }
}

function ConvertTo-List {
    param($Value)
    if ($null -eq $Value) { return @() }
    return @($Value)
}

$account = (Invoke-AwsJson @("sts", "get-caller-identity")).Account
$roleArn = "arn:aws:iam::${account}:role/$RoleName"
$modelArn = "arn:aws:bedrock:${Region}::foundation-model/$ModelId"
Write-Host "Role   $roleArn"
Write-Host "Model  $modelArn"
Write-Host ""

# --- 1. What is attached to the role -------------------------------------------------------
$role = (Invoke-AwsJson @("iam", "get-role", "--role-name", $RoleName)).Role
Write-Check "max session duration is 1 hour" ($role.MaxSessionDuration -eq 3600) "got $($role.MaxSessionDuration)"
Write-Check "no permissions boundary needed or set" ($null -eq $role.PermissionsBoundary) "boundary $($role.PermissionsBoundary.PermissionsBoundaryArn)"

$trust = @(ConvertTo-List $role.AssumeRolePolicyDocument.Statement)
$principals = @()
foreach ($s in $trust) { $principals += @(ConvertTo-List $s.Principal.AWS) }
$trustActions = @()
foreach ($s in $trust) { $trustActions += @(ConvertTo-List $s.Action) }
$badPrincipals = @($principals | Where-Object { $_ -eq "*" -or $_ -like "*:root" -or $_ -notlike "arn:aws:iam::*" })
$otherPrincipalTypes = @($trust | Where-Object { $_.Principal.Service -or $_.Principal.Federated })
Write-Check "trust: only named IAM users or roles ($($principals -join ', '))" (($badPrincipals.Count -eq 0) -and ($otherPrincipalTypes.Count -eq 0) -and ($principals.Count -ge 1)) "bad: $($badPrincipals -join ', ')"
Write-Check "trust: only sts:AssumeRole" ((@($trustActions | Where-Object { $_ -ne "sts:AssumeRole" })).Count -eq 0) "actions: $($trustActions -join ', ')"

$attached = @(ConvertTo-List (Invoke-AwsJson @("iam", "list-attached-role-policies", "--role-name", $RoleName)).AttachedPolicies)
Write-Check "no managed policies attached" ($attached.Count -eq 0) "attached: $(($attached | ForEach-Object { $_.PolicyArn }) -join ', ')"

$inlineNames = @(ConvertTo-List (Invoke-AwsJson @("iam", "list-role-policies", "--role-name", $RoleName)).PolicyNames)
Write-Check "exactly one inline policy, $PolicyName" (($inlineNames.Count -eq 1) -and ($inlineNames[0] -eq $PolicyName)) "inline: $($inlineNames -join ', ')"

if ($inlineNames -contains $PolicyName) {
    $doc = (Invoke-AwsJson @("iam", "get-role-policy", "--role-name", $RoleName, "--policy-name", $PolicyName)).PolicyDocument
    $statements = @(ConvertTo-List $doc.Statement)
    Write-Check "inline policy has one statement" ($statements.Count -eq 1) "got $($statements.Count)"
    if ($statements.Count -ge 1) {
        $st = $statements[0]
        $actions = @(ConvertTo-List $st.Action)
        $resources = @(ConvertTo-List $st.Resource)
        $keys = @($st.PSObject.Properties.Name | Where-Object { @("Sid", "Effect", "Action", "Resource") -notcontains $_ })
        Write-Check "statement effect is Allow" ($st.Effect -eq "Allow") "got $($st.Effect)"
        Write-Check "statement action is only bedrock:InvokeModel" (($actions.Count -eq 1) -and ($actions[0] -eq "bedrock:InvokeModel")) "got $($actions -join ', ')"
        Write-Check "statement resource is only $modelArn" (($resources.Count -eq 1) -and ($resources[0] -eq $modelArn)) "got $($resources -join ', ')"
        Write-Check "statement has no NotAction, NotResource or Condition" ($keys.Count -eq 0) "extra keys: $($keys -join ', ')"
    }
}

# --- 2. What IAM decides (policy simulator) -------------------------------------------------
function Get-Decision {
    param([string]$Action, [string]$Resource)
    $r = Invoke-AwsJson @("iam", "simulate-principal-policy", "--policy-source-arn", $roleArn, "--action-names", $Action, "--resource-arns", $Resource)
    return $r.EvaluationResults[0].EvalDecision
}

$allowed = Get-Decision "bedrock:InvokeModel" $modelArn
Write-Check "simulator: InvokeModel on $ModelId is allowed" ($allowed -eq "allowed") "got $allowed"

$mustBeDenied = @(
    @("bedrock:InvokeModel", "arn:aws:bedrock:${Region}::foundation-model/amazon.nova-micro-v1:0"),
    @("bedrock:InvokeModel", "arn:aws:bedrock:${Region}::foundation-model/amazon.nova-pro-v1:0"),
    @("bedrock:InvokeModel", "arn:aws:bedrock:eu-central-1::foundation-model/$ModelId"),
    @("bedrock:InvokeModel", "arn:aws:bedrock:${Region}:${account}:inference-profile/eu.$ModelId"),
    @("bedrock:InvokeModelWithResponseStream", $modelArn),
    @("bedrock:ListFoundationModels", "*"),
    @("bedrock:CreateModelInvocationJob", "*"),
    @("s3:GetObject", "arn:aws:s3:::any-bucket/any-key"),
    @("ssm:SendCommand", "*"),
    @("ec2:RunInstances", "*"),
    @("iam:PassRole", "*"),
    @("iam:CreateAccessKey", "*"),
    @("sts:AssumeRole", "*")
)
foreach ($pair in $mustBeDenied) {
    $decision = Get-Decision $pair[0] $pair[1]
    Write-Check ("simulator: " + $pair[0] + " on " + $pair[1] + " is denied") ($decision -ne "allowed") "got $decision"
}

Write-Host ""
if ($script:failures -eq 0) {
    Write-Host "All checks passed: $RoleName can call bedrock:InvokeModel on $ModelId and nothing else."
    exit 0
}
Write-Host "$($script:failures) check(s) failed." -ForegroundColor Red
exit 1
