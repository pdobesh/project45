"""Load the evidence of one case and prepare it for the model.

This is the only code that turns evidence files into prompt text (CLAUDE.md, agent rules). It reads
the five evidence files of a case by name and nothing else from the case directory. For each file:

1. redact()            secrets and e-mail addresses become [REDACTED:<kind>];
2. truncate            longer than 4 000 characters: keep the first ~3 000 and the last ~1 000,
                       cut at line boundaries, with one marker line in between;
3. number lines        "L001: ...", so an answer can point to the lines it relies on (decision E3).

Redaction runs before truncation, so a cut can never leave half a secret behind. The same Evidence
text goes into prompts and recordings.

    python evidence.py --dump .scratch/prompt-dump     # write what the model would see, per case
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

from redact import redact

PROFILES = ("node_disk", "node_kernel", "k8s_workload", "k8s_release", "backup_status")
LIMIT_CHARS = 4000
HEAD_CHARS = 3000
TAIL_CHARS = 1000
MAX_LINE_CHARS = 1000
CASES_DIR = Path(__file__).resolve().parent / "cases"


@dataclass(frozen=True)
class Evidence:
    profile: str
    text: str  # numbered lines: exactly what the model receives
    lines: tuple[str, ...]  # the same lines without numbers; lines[n - 1] is "Lnnn"
    truncated: bool
    raw_chars: int  # characters after redaction, before truncation
    redactions: dict[str, int] = field(default_factory=dict)


def prepare(profile: str, raw: str) -> Evidence:
    """Redact, truncate and number one evidence text."""
    if profile not in PROFILES:
        raise ValueError(f"unknown evidence profile: {profile}")
    redacted, counts = redact(raw)
    lines = [_cap(line) for line in redacted.splitlines()]
    kept, truncated = _truncate(lines)
    text = "\n".join(f"L{n:03d}: {line}" for n, line in enumerate(kept, start=1))
    return Evidence(profile, text, tuple(kept), truncated, len(redacted), counts)


def load_case(case_dir: Path) -> dict[str, Evidence]:
    """Read the five evidence files of one case, by name, and prepare each."""
    evidence = {}
    for profile in PROFILES:
        path = Path(case_dir) / f"{profile}.txt"
        evidence[profile] = prepare(profile, path.read_text(encoding="utf-8"))
    return evidence


def _cap(line: str) -> str:
    if len(line) <= MAX_LINE_CHARS:
        return line
    return f"{line[:MAX_LINE_CHARS]} [... {len(line) - MAX_LINE_CHARS} characters cut]"


def _truncate(lines: list[str]) -> tuple[list[str], bool]:
    if sum(len(line) + 1 for line in lines) <= LIMIT_CHARS:
        return lines, False
    head: list[str] = []
    size = 0
    for line in lines:
        if size + len(line) + 1 > HEAD_CHARS:
            break
        head.append(line)
        size += len(line) + 1
    tail: list[str] = []
    size = 0
    for line in reversed(lines[len(head) :]):
        if size + len(line) + 1 > TAIL_CHARS:
            break
        tail.append(line)
        size += len(line) + 1
    tail.reverse()
    dropped = lines[len(head) : len(lines) - len(tail)]
    chars = sum(len(line) + 1 for line in dropped)
    marker = f"[... {len(dropped)} lines ({chars} characters) truncated ...]"
    return head + [marker] + tail, True


def _dump(target: Path, cases_dir: Path) -> int:
    case_ids = sorted(p.name for p in cases_dir.iterdir() if p.is_dir())
    for case_id in case_ids:
        out = target / case_id
        out.mkdir(parents=True, exist_ok=True)
        for profile, ev in load_case(cases_dir / case_id).items():
            (out / f"{profile}.txt").write_text(ev.text + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {len(case_ids)} cases x {len(PROFILES)} profiles to {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dump", type=Path, required=True, help="directory for the prepared texts")
    parser.add_argument("--cases", type=Path, default=CASES_DIR)
    args = parser.parse_args(argv)
    return _dump(args.dump, args.cases)


if __name__ == "__main__":
    sys.exit(main())
