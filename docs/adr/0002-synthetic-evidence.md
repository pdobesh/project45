# ADR 0002: Synthetic evidence corpus

Date: 2026-12-13. Status: accepted for this week.

## Context

Brief 5 asks for at least 9 recorded cases from `results/evidence/` of Briefs 3 and 4 (disk, OOM,
release and backup drills). Those briefs were not done, so no recorded evidence exists, and neither do
the `rl-evidence` tool profiles.

## Decision

The corpus is generated. `triage-agent/casegen/specs/<id>.yaml` describes each case (host, pods,
timestamps, sizes, fault). Templates render realistic command output for five read-only tool profiles:
`node_disk`, `node_kernel`, `k8s_workload`, `k8s_release`, `backup_status`. Every case also gets a
`meta.json` with `synthetic: true`, its spec, its base case and, for injection cases, the inserted string.
The model never sees `meta.json` or `expected.json`.

When real evidence from Briefs 3 and 4 exists, it replaces the generated files. The evidence loader, the
tools, the expected answers and the evaluation stay the same.

## Consequences

- The cases, the expected answers and the 50-line baseline rules come from the same author. That favours
  the rules. To limit it, cases are written first, rules after, and every case has unrelated noise lines.
- The README states that the corpus is synthetic next to every results table.
- Fake secrets used to test redaction are the AWS documentation examples (`AKIAIOSFODNN7EXAMPLE`), so
  secret scanning and push protection treat them as examples, not as leaks.
