# project45 — Triage agent, offline

A small triage agent on Amazon Bedrock (Nova Lite, `eu-north-1`). It reads recorded evidence of
operations drills, names the root cause and proposes a class of action. It has its own IAM identity
that can invoke one model and nothing else, read-only replay tools, a policy layer and a schema check,
and it is measured against a 50-line rule script. CI never calls the model: it replays recordings.

The plan and all decisions are in [PLAN.md](PLAN.md). Status: Phase 1 is done (role `rl-triage` applied and verified);
Phase 2 (evidence corpus, redaction, evidence loader) is done and waits for the owner's review of the expected answers;
Phase 3 (agent, policy, baseline rules) is done and passed its checkpoint with two paid calls on a healthy case.

| Path | What |
|---|---|
| `bootstrap/` | Terraform, applied once by the owner: IAM role `rl-triage` (`bedrock:InvokeModel` on one model) |
| `triage-agent/` | Agent, policy, baseline rules, cases, recordings, evaluation *(Phases 2–4)* |
| `results/agent/` | Evaluation results per date *(Phase 4)* |
| `docs/adr/` | Architecture decisions |
| `.github/workflows/` | `terraform.yml` (fmt, validate, test; no AWS) and `triage.yml` *(Phase 5, replay; no AWS)* |

## Bootstrap (owner, once)

Prerequisites: admin credentials in a local AWS profile (here `tf-admin`) and the account's shared Terraform
state bucket. Behind a TLS-inspecting proxy the AWS CLI needs `ca_bundle` in the profile; Terraform on Windows
uses the Windows certificate store. See PLAN.md section 3.

```powershell
cd bootstrap
copy terraform.tfvars.example terraform.tfvars   # fill in the principal ARN(s)
copy backend.hcl.example backend.hcl             # fill in the state bucket
$env:AWS_PROFILE = "tf-admin"
terraform init -backend-config=backend.hcl
terraform plan -out tfplan
terraform apply tfplan
terraform output -raw aws_config_snippet         # add the printed block to ~/.aws/config
Remove-Item Env:AWS_PROFILE
.\verify.ps1                                     # proves rl-triage can do exactly one thing
```

The state lives in the shared bucket under `project45/bootstrap/terraform.tfstate`, with S3 native locking.
The bucket name stays in the gitignored `backend.hcl`. A read-only identity can plan with `-lock=false`.

## First model call

```powershell
cd triage-agent
python -m venv ..\.venv
..\.venv\Scripts\pip install --require-hashes -r requirements.txt
..\.venv\Scripts\python smoke.py                                  # profile rl-triage, Nova Lite: must print OK
..\.venv\Scripts\python smoke.py --model amazon.nova-micro-v1:0   # must fail with AccessDeniedException
```

## Evidence corpus and tests

The 15 cases under `triage-agent/cases/` are **synthetic** (ADR 0002): generated from
`triage-agent/casegen/specs/*.yaml`. Edit a spec, never a case file, then rebuild. All commands run from
`triage-agent/` and need no AWS credentials:

```powershell
..\.venv\Scripts\pip install --require-hashes -r requirements-ci.txt
..\.venv\Scripts\python -m casegen.build            # writes cases/<id>/ and casegen/review.md
..\.venv\Scripts\python -m casegen.build --check    # exit 1 if committed files differ from the specs
..\.venv\Scripts\python -m pytest
..\.venv\Scripts\python evidence.py --dump .scratch\prompt-dump   # exactly what the model would see
```

`casegen/review.md` lists every case with its expected answer and the evidence behind it.

## Agent

The agent reads evidence only through five read-only tools and answers with the `report_triage` tool.
Every answer goes through the schema, the evidence-reference check and the policy table; any violation
ends as `escalate`. From `triage-agent/`:

```powershell
..\.venv\Scripts\python agent.py --case healthy-01                       # tool mode, profile rl-triage (paid)
..\.venv\Scripts\python agent.py --case healthy-01 --single-shot         # one call with all evidence (paid)
..\.venv\Scripts\python agent.py --case healthy-01 --record .scratch\run1  # also write step<k>.json
..\.venv\Scripts\python agent.py --case healthy-01 --replay .scratch\run1  # no AWS: replay a recording
..\.venv\Scripts\python baseline_rules.py                                # the rule script on every case
```

## Evaluation

Every case runs 3 times in tool mode, 3 times in single-shot mode and once through the rule script.
From `triage-agent/`:

```powershell
..\.venv\Scripts\python -m evals.run --live                       # owner's go-ahead: about 20 minutes, a few cents
..\.venv\Scripts\python -m evals.run --live --resume               # continue an aborted run; finished runs replay for free
..\.venv\Scripts\python -m evals.run --replay recordings\<date>     # no AWS: same code, same results
..\.venv\Scripts\python -m evals.gates ..\results\agent\<date>.replay.json --recordings recordings\<date>
..\.venv\Scripts\python -m evals.gates ..\results\agent\<date>.json --write-baseline   # once, after the first live run
```

A live run writes `recordings/<date>/` (one file per model call, redacted, plus `manifest.json` with the git
SHA, the price snapshot and the cost) and `results/agent/<date>.json`. The metrics are defined in
`evals/metrics.py`.

## Price

`triage-agent/pricing.json` holds the on-demand price of Nova Lite in `eu-north-1`, read from the AWS
Price List API with its publication date. Refresh it with `..\.venv\Scripts\python pricing.py`
(any profile that may call `pricing:GetProducts`; `rl-triage` may not).

## Security review

`.claude/agents/public-repo-security.md` is a read-only Claude Code subagent for this public
repository. Run it before every push and after any change to workflows, `bootstrap/` or recordings.
