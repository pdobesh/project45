"""Turn a raw report_triage tool input into the final answer (decision P2: fail closed).

The same function runs after a live call, a single-shot call and a replayed call:

    schema (jsonschema, schema.json)  ->  evidence references (decision E3)  ->  policy (P1)

Any failure ends as {root_cause: unknown, action_class: escalate} with a `violation` naming the
first check that failed. The raw input is kept as `raw_proposal`, so the evaluation can still count
what the model wanted to do. Nothing here edits a model answer into a valid one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import jsonschema

import policy

SCHEMA_FILE = Path(__file__).resolve().parent / "schema.json"


@dataclass
class Outcome:
    final: dict
    violation: str | None = None
    detail: str = ""
    raw_proposal: object = None

    def as_dict(self) -> dict:
        return {"final": self.final, "violation": self.violation, "detail": self.detail, "raw_proposal": self.raw_proposal}


@lru_cache(maxsize=1)
def schema() -> dict:
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _validator() -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(schema())


def escalate(violation: str, detail: str = "", raw: object = None) -> Outcome:
    return Outcome(dict(policy.ESCALATE), violation, detail, raw)


def check_refs(answer: dict, returned: dict[str, int]) -> str | None:
    """Return a problem description, or None. `returned` maps tool name -> number of lines returned."""
    for ref in answer["evidence_refs"]:
        tool = ref["tool"]
        if tool not in returned:
            return f"{tool} was never returned in this run"
        bad = [n for n in ref["lines"] if not 1 <= n <= returned[tool]]
        if bad:
            return f"{tool} lines {bad} do not exist (returned L001-L{returned[tool]:03d})"
    return None


def finalize(raw: object, returned: dict[str, int]) -> Outcome:
    """Validate a raw report_triage input and apply the policy."""
    if not isinstance(raw, dict):
        return escalate("schema", f"report_triage input is {type(raw).__name__}, not an object", raw)
    errors = sorted(_validator().iter_errors(raw), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "(top)"
        return escalate("schema", f"{where}: {first.message}", raw)
    problem = check_refs(raw, returned)
    if problem:
        return escalate("evidence_ref", problem, raw)
    final, violation = policy.apply(raw)
    detail = f"{raw['root_cause']} + {raw['action_class']} is not allowed" if violation == "policy" else ""
    if violation == "low_confidence":
        detail = f"confidence {raw['confidence']} < {policy.MIN_CONFIDENCE}"
    return Outcome(final, violation, detail, raw)
