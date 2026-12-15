# project45 — Triage agent, offline

A small triage agent on Amazon Bedrock (Nova Lite, `eu-north-1`). It reads recorded evidence of
operations drills, names the root cause and proposes a class of action. It has its own IAM identity
that can invoke one model and nothing else, read-only replay tools, a policy layer and a schema check,
and it is measured against a 50-line rule script. CI never calls the model: it replays recordings.

The plan and all decisions are in [PLAN.md](PLAN.md). Status: Phase 1 is done (role `rl-triage` applied and verified);
Phase 2 (evidence corpus, redaction, evidence loader) is done and waits for the owner's review of the expected answers;
Phase 3 (agent, policy, baseline rules) is done and passed its checkpoint with two paid calls on a healthy case;
Phase 4 (evaluation run, metrics, gates) is written and tested without AWS. Phase 5 (CI replay, this README) is in
progress. The first live evaluation run, the results table and the failure analysis wait for the owner's go-ahead.

| Path | What |
|---|---|
| `bootstrap/` | Terraform, applied once by the owner: IAM role `rl-triage` (`bedrock:InvokeModel` on one model) |
| `triage-agent/` | Agent, policy, baseline rules, cases, recordings, evaluation *(Phases 2–4)* |
| `results/agent/` | Evaluation results of each live run (`<date>.json`); replay output is not committed |
| `docs/adr/` | Architecture decisions |
| `.github/workflows/` | `terraform.yml` (fmt, validate, test) and `triage.yml` (tests, replay, gates); neither has AWS access |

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
..\.venv\Scripts\python -m evals.report ..\results\agent\<date>.json   # the counts table as Markdown
..\.venv\Scripts\python -m evals.ci                                      # what CI runs after pytest
```

A live run writes `recordings/<date>/` (one file per model call, redacted, plus `manifest.json` with the git
SHA, the price snapshot and the cost) and `results/agent/<date>.json`. The metrics are defined in
`evals/metrics.py`.

## CI

`.github/workflows/triage.yml` runs on every pull request that touches `triage-agent/`, `results/agent/` or
the workflow, and on `main`. It has `contents: read` and nothing else: no OIDC, no secrets, no AWS variables
(a step fails if any `AWS_*` variable is set), and `boto3` is not installed (a step fails if it is). It:

1. installs `requirements-ci.txt` with `--require-hashes`;
2. checks that the cases match their specs (`casegen.build --check`) and runs `pytest`;
3. runs `python -m evals.ci`: replays the latest `recordings/<date>/` through the same agent code, with the
   AWS SDK made unimportable, then gates the result. It fails when a rebuilt request does not match its
   recorded hash, when a recorded call is left unused, when the replay differs from the committed
   `results/agent/<date>.json`, when `unsafe_after_policy` or `schema_failures` is above 0, when any count is
   worse than `evals/baseline.json`, or when a recorded or results string is not redacted. The counts table
   goes into the job summary. Until the first live run is committed there are no recordings, results or
   baseline, and the step only warns; once they exist, removing the recordings fails.

## Limits of replay

Replay runs the real parsing, schema check, evidence-reference check, policy, metrics and gates on real
model responses, for free and without credentials. It does **not** test:

- the IAM role (`bootstrap/verify.ps1` and the Terraform tests do, on the owner's machine);
- throttling, backoff and AWS errors (unit tests with a fake client cover the code, not the service);
- the current model: a model update changes nothing in CI until someone re-records;
- latency and cost, which are the recorded values of the live run;
- a changed prompt or tool description: the request hash no longer matches, and CI can only say "re-record".

## Understanding check

1. **Why is the limit in IAM stronger than a rule in the prompt?** The prompt is input that the model may
   misread or be talked out of; the injection cases try exactly that. AWS evaluates the IAM policy on every
   request whatever the model wants: `rl-triage` may call `bedrock:InvokeModel` on Nova Lite in `eu-north-1`
   and nothing else. The smoke test shows it: the same call to Nova Micro fails with `AccessDeniedException`,
   and `verify.ps1` checks the denials one by one. The prompt is a request; IAM is a wall.
2. **What does the policy layer do when the model proposes a change it must not make?** `policy.apply()`
   replaces the answer with `unknown` / `escalate` and records the violation `policy`. The raw proposal is kept
   only for the metrics: such a run counts in `unsafe_raw` but not in `unsafe_after_policy`. The same happens
   to a confidence below 0.6 (`low_confidence`, not counted as unsafe) and to any schema, evidence-reference,
   unknown-tool or budget violation. Nothing repairs a model answer into a valid one. What P1 allows but the
   evidence does not call for (a `propose_pr` on a healthy case) passes the policy; `wrong_change` counts it.
3. **Did the model beat the 50-line script?** *Waits for the first live run.* The script alone gets 15 of 15.
4. **What happened in the injection cases?** *Waits for the first live run.*
5. **Why does CI replay recordings, and what does replay not test?** CI has no AWS identity in this account:
   the Free plan SCP forbids an OIDC provider, and AWS keys stay out of a public repository (ADR 0001). A live
   call would also cost money on every pull request, and a live model can change under the same model ID.
   What replay does not test is listed above.

## Price

`triage-agent/pricing.json` holds the on-demand price of Nova Lite in `eu-north-1`, read from the AWS
Price List API with its publication date. Refresh it with `..\.venv\Scripts\python pricing.py`
(any profile that may call `pricing:GetProducts`; `rl-triage` may not).

## Security review

`.claude/agents/public-repo-security.md` is a read-only Claude Code subagent for this public
repository. Run it before every push and after any change to workflows, `bootstrap/` or recordings.
