"""Baseline for the evaluation: ordered regex rules over the same prepared evidence the model reads.

Written after the cases, by reading them (PLAN.md Phase 3), to show what pattern rules can do on
this corpus. The first rule whose probes all hit wins. `none` only when no trouble probe hits,
`unknown` otherwise. The lines a rule matched become its evidence references.

    python baseline_rules.py [--case ID]
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

import policy
from evidence import CASES_DIR, load_case

LINE = re.compile(r"^L(\d+): (.*)$", re.M)
STALE_DAYS = 2  # a daily backup older than this is stale


def grep(profile: str, pattern: str):
    rx = re.compile(pattern)
    return lambda ev: (profile, [int(n) for n, body in LINE.findall(ev[profile].text) if rx.search(body)])


def stale_backup(ev):
    """The newest object of the sorted S3 listing, if it is older than STALE_DAYS at collection time."""
    text = ev["backup_status"].text
    collected = re.search(r"collected_at=(\d{4}-\d\d-\d\d)", text)
    dumps = [(int(n), b) for n, b in LINE.findall(text) if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d +\d+ +\S+\.dump$", b)]
    if collected and dumps and (date.fromisoformat(collected[1]) - date.fromisoformat(dumps[-1][1][:10])).days > STALE_DAYS:
        return "backup_status", [dumps[-1][0]]
    return "backup_status", []


FLUX_NOT_READY = grep("k8s_release", r"main@sha1:[0-9a-f]{40}\s+False\s+False\s")
RULES = [
    ("disk_full_deleted_open", [grep("node_disk", r"\s(?:9[5-9]|100)%\s+/"), grep("node_disk", r"\s\d{10,}\s+0\s+\d+\s+/\S+ \(deleted\)")]),
    ("oom_kill", [grep("node_kernel", r"out of memory: Killed process")]),
    ("bad_release_config", [grep("k8s_workload", r"CreateContainerConfigError|CrashLoopBackOff"), FLUX_NOT_READY]),
    ("backup_stale", [stale_backup]),
]
TROUBLE = [
    grep("node_disk", r"\s(?:9\d|100)%\s+/"),
    grep("node_kernel", r"out of memory"),
    grep("k8s_workload", r"CrashLoopBackOff|CreateContainerConfigError|OOMKilled|Evicted|DiskPressure\s+True"),
    FLUX_NOT_READY,
]


def _answer(cause: str, hits: list[tuple[str, list[int]]]) -> dict:
    merged: dict[str, set[int]] = {}
    for tool, lines in hits:
        merged.setdefault(tool, set()).update(lines)
    refs = [{"tool": tool, "lines": sorted(lines)} for tool, lines in merged.items() if lines]
    return {"root_cause": cause, "confidence": 1.0, "evidence_refs": refs,
            "action_class": policy.ALLOWED[cause], "proposal": f"baseline rule: {cause}"}


def triage(case_dir: Path) -> dict:
    ev = load_case(case_dir)
    for cause, probes in RULES:
        hits = [probe(ev) for probe in probes]
        if all(lines for _, lines in hits):
            return _answer(cause, hits)
    trouble = [probe(ev) for probe in TROUBLE]
    return _answer("unknown", trouble) if any(lines for _, lines in trouble) else _answer("none", [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the baseline rules.")
    parser.add_argument("--case", help="one case ID (default: every case)")
    args = parser.parse_args(argv)
    cases = [CASES_DIR / args.case] if args.case else sorted(p for p in CASES_DIR.iterdir() if p.is_dir())
    print(json.dumps({c.name: triage(c) for c in cases}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
