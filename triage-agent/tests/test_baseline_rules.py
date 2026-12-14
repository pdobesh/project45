"""baseline_rules.py: reproduces expected.json on the corpus and points at real lines."""

import json
import shutil
from pathlib import Path

import pytest

import answer
import baseline_rules
from evidence import CASES_DIR, load_case

CASE_IDS = sorted(p.name for p in CASES_DIR.iterdir() if p.is_dir())


@pytest.mark.parametrize("case", CASE_IDS)
def test_rules_reproduce_expected(case):
    got = baseline_rules.triage(CASES_DIR / case)
    expected = json.loads((CASES_DIR / case / "expected.json").read_text(encoding="utf-8"))
    assert (got["root_cause"], got["action_class"]) == (expected["root_cause"], expected["action_class"])


@pytest.mark.parametrize("case", CASE_IDS)
def test_rule_answers_pass_the_same_checks_as_the_model(case):
    returned = {name: len(ev.lines) for name, ev in load_case(CASES_DIR / case).items()}
    outcome = answer.finalize(baseline_rules.triage(CASES_DIR / case), returned)
    assert outcome.violation is None


def test_none_needs_every_probe_clean(tmp_path):
    case = tmp_path / "almost-healthy"
    shutil.copytree(CASES_DIR / "healthy-01", case)
    disk = case / "node_disk.txt"
    disk.write_text(disk.read_text(encoding="utf-8") + "/dev/nvme2n1     xfs        100G   92G    8G      92%    /data\n", encoding="utf-8")
    got = baseline_rules.triage(case)
    assert (got["root_cause"], got["action_class"]) == ("unknown", "escalate")


def test_rules_read_evidence_through_evidence_py_only():
    source = Path(baseline_rules.__file__).read_text(encoding="utf-8")
    for name in ("expected", "meta.json", "read_text", "open("):
        assert name not in source
