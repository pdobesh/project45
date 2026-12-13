# project45

Learning project "Brief 5: Triage agent, offline". The plan, phases and decisions are in PLAN.md.

This repository is **public**. Every commit on every branch is published and stays in history.

## Security gate

- Run the `public-repo-security` subagent (`.claude/agents/public-repo-security.md`):
  - before every `git push`, on the commits being pushed and the working tree;
  - before a commit that touches `.github/workflows/`, `bootstrap/`, `triage-agent/recordings/`, `.gitignore` or this file;
  - after a change to the GitHub repository settings (ruleset, Actions permissions).
- Verdict BLOCK: do not commit or push. Tell the owner every BLOCK finding and propose the fix.
- Verdict WARN: tell the owner the findings and push only after the owner agrees.
- Verdict PASS: go ahead, and say in one line that the check passed.
- If the agent reports that a secret is already on GitHub, the first step is to revoke or rotate it. Rewriting history comes after and is the owner's decision.

## Never commit

- AWS access keys, any token or password, private keys.
- Terraform state, plan files, `bootstrap/terraform.tfvars`, `bootstrap/backend.hcl`.
- A recording or prompt dump that has not gone through `redact.py`.
- The owner's personal email address or absolute paths with the Windows user name. Commits use the GitHub noreply address set in the local git config.

## Agent rules (the point of this brief)

- The model never sees `expected.json` or `meta.json`. Only `evidence.py` builds prompts, and it reads the five evidence files by name.
- The agent gets no write tool. Every tool returns recorded evidence of the current case and nothing else.
- Every evidence text goes through truncation and `redact.py` before it reaches a prompt or a recording.
- A violation (schema, evidence reference, unknown tool, step or token budget, policy) ends as `escalate`. Never "repair" a model answer into a valid one.

## AWS

- Claude uses the read-only profile `default` for checks and for `terraform plan -lock=false` (the read-only user cannot write the state lock). `terraform apply`, changes to `~/.aws/config` and anything in the AWS console are owner-only.
- Claude never uses the admin profile `tf-admin`, not even for a read-only call. `.claude/settings.json` enforces this and denies `terraform apply`, `destroy`, `import`, `state rm|mv|push` and `taint`.
- Claude may make single test calls to the model (`smoke.py`, one case). A full `python -m evals.run --live` costs money and takes about 35 minutes: Claude starts it only when the owner asks.
- CI has **no** AWS access: no OIDC (the Free plan SCP forbids an OIDC provider anyway), no `id-token: write`, no AWS secrets or variables. CI only replays committed recordings (`docs/adr/0001-no-aws-access-from-ci.md`).

## Conventions

- `main` is protected by the ruleset `main-protection`. Work on a branch and merge through a pull request; direct pushes to `main` are rejected.
- Merge pull requests with the rebase method only (`gh pr merge --rebase`). After every merge, check the new commits' author emails.
- Repository files are written in English.
- Python 3.12, dependencies pinned with hashes (`pip install --require-hashes -r triage-agent/requirements.txt`). Run Python from `triage-agent/`.
- Terraform version pinned in `.terraform-version`; `bootstrap/.terraform.lock.hcl` is committed with hashes for `windows_amd64` and `linux_amd64`.
- Owner-only steps in PLAN.md (AWS profiles, bootstrap apply, GitHub settings, hand-checking `expected.json`) are not done by Claude unless the owner asks.
