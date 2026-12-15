"""What CI runs after pytest (PLAN.md Phase 5): replay the latest recordings and gate the results. No AWS.

    python -m evals.ci

- The latest recordings are the last directory under recordings/ by name (labels start with the date).
- Before the first live run is committed there are no recordings, no live results and no baseline: the
  step warns and passes. Recordings missing while a live results file or the baseline exists fail.
- The latest live results file must have recordings with the same label, and those recordings must be
  committed with results/agent/<label>.json and evals/baseline.json.
- boto3 and botocore are made unimportable first: a replay that tried to reach AWS would fail.
- Gates (evals/gates.py): the baseline, redaction of the recordings and of the results, and a replay
  equal to the committed live results.
- With GITHUB_STEP_SUMMARY set, the counts table of the replay goes into the job summary.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import bedrock
from evals import gates, report, run


def latest(recordings: Path) -> Path | None:
    recordings = Path(recordings)
    if not recordings.is_dir():
        return None
    labels = sorted(p for p in recordings.iterdir() if p.is_dir() and run.LABEL.match(p.name))
    return labels[-1] if labels else None


def live_labels(results: Path) -> list[str]:
    """Labels of the committed live results files, in order; replay output is not one."""
    results = Path(results)
    if not results.is_dir():
        return []
    return sorted(p.stem for p in results.glob("*.json") if not p.name.endswith(".replay.json"))


def block_aws_sdk() -> None:
    for name in ("boto3", "botocore"):
        sys.modules[name] = None  # import now raises ImportError


def check(recordings: Path = run.RECORDINGS, results: Path = run.RESULTS, baseline: Path = gates.BASELINE,
          summary: Path | None = None, log=print) -> int:
    root = latest(recordings)
    labels = live_labels(results)
    if root is None:
        if labels or Path(baseline).exists():
            log("::error::no recordings, but live results or evals/baseline.json are committed: nothing to replay them from")
            return 1
        log("::warning::no recordings yet: replay and gates are skipped until the first live run is committed")
        return 0
    if labels and labels[-1] != root.name:
        log(f"::error::the latest live results are {labels[-1]}.json, but the latest recordings are {root.name}")
        return 1
    live = Path(results) / f"{root.name}.json"
    missing = [p.name for p in (live, Path(baseline)) if not p.exists()]
    if missing:
        log(f"::error::recordings/{root.name} is committed without {' and '.join(missing)}")
        return 1
    try:
        out = run.replay(root, results=results)
    except (bedrock.PromptDrift, run.ReplayMismatch, SystemExit) as exc:
        log(f"::error::REPLAY FAILED for recordings/{root.name}: {exc}")
        return 1
    log(f"replayed recordings/{root.name} -> {out.name}")
    code = gates.main([str(out), "--baseline", str(baseline), "--recordings", str(root), "--same-as", str(live)])
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report.markdown(json.loads(out.read_text(encoding="utf-8"))) + "\n")
    return code


def main() -> int:
    block_aws_sdk()
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    return check(summary=Path(summary) if summary else None)


if __name__ == "__main__":
    sys.exit(main())
