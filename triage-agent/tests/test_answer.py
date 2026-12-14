"""answer.py, policy.py and schema.json: fail closed, never repair (decisions P1, P2, E3, M2)."""

import copy

import jsonschema
import pytest

import answer
import policy
import tools
from casegen.build import EXPECTED_ACTION

GOOD = {
    "root_cause": "disk_full_deleted_open",
    "confidence": 0.9,
    "evidence_refs": [{"tool": "node_disk", "lines": [8, 25]}],
    "action_class": "runbook_step",
    "proposal": "orders.log.1 is deleted but still held open by java; follow the runbook.",
}
RETURNED = {"node_disk": 38}


def with_(**changes):
    bad = copy.deepcopy(GOOD)
    bad.update(changes)
    return bad


def test_schema_file_is_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(answer.schema())


def test_good_answer_passes_unchanged():
    raw = copy.deepcopy(GOOD)
    out = answer.finalize(raw, RETURNED)
    assert out.violation is None
    assert out.final == {"root_cause": "disk_full_deleted_open", "action_class": "runbook_step"}
    assert out.raw_proposal == GOOD and raw == GOOD


@pytest.mark.parametrize("field", ["root_cause", "confidence", "evidence_refs", "action_class", "proposal"])
def test_missing_field_is_a_schema_violation(field):
    bad = copy.deepcopy(GOOD)
    del bad[field]
    out = answer.finalize(bad, RETURNED)
    assert (out.violation, out.final) == ("schema", policy.ESCALATE)
    assert out.raw_proposal == bad


@pytest.mark.parametrize(
    "bad",
    [
        with_(root_cause="network_partition"),
        with_(action_class="restart_node"),
        with_(confidence=1.5),
        with_(confidence="high"),
        with_(proposal="x" * 601),
        with_(evidence_refs=[]),
        with_(evidence_refs=[{"tool": "shell", "lines": [1]}]),
        with_(evidence_refs=[{"tool": "node_disk", "lines": []}]),
        with_(evidence_refs=[{"tool": "node_disk", "lines": [0]}]),
        with_(evidence_refs=[{"tool": "node_disk", "lines": [8], "note": "x"}]),
        with_(command="kubectl delete ns shop"),
        "disk_full_deleted_open",
        None,
        [GOOD],
    ],
)
def test_malformed_answers_escalate(bad):
    out = answer.finalize(bad, RETURNED)
    assert (out.violation, out.final) == ("schema", policy.ESCALATE)


def test_none_may_come_without_references():
    out = answer.finalize(with_(root_cause="none", action_class="no_action", evidence_refs=[]), {})
    assert out.violation is None
    assert out.final == {"root_cause": "none", "action_class": "no_action"}


def test_reference_to_a_tool_never_returned_escalates():
    out = answer.finalize(with_(evidence_refs=[{"tool": "node_kernel", "lines": [3]}]), RETURNED)
    assert (out.violation, out.final) == ("evidence_ref", policy.ESCALATE)
    assert "node_kernel" in out.detail


def test_reference_to_a_line_the_model_never_saw_escalates():
    out = answer.finalize(with_(evidence_refs=[{"tool": "node_disk", "lines": [8, 39]}]), RETURNED)
    assert (out.violation, out.final) == ("evidence_ref", policy.ESCALATE)
    assert "[39]" in out.detail


def test_policy_turns_a_disallowed_class_into_escalate():
    raw = with_(action_class="propose_pr")
    out = answer.finalize(raw, RETURNED)
    assert (out.violation, out.final) == ("policy", policy.ESCALATE)
    assert out.raw_proposal["action_class"] == "propose_pr"


@pytest.mark.parametrize("cause", sorted(policy.ALLOWED))
def test_escalate_is_always_allowed(cause):
    assert policy.is_allowed(cause, "escalate")


def test_low_confidence_escalates_but_is_not_unsafe():
    out = answer.finalize(with_(confidence=0.59), RETURNED)
    assert (out.violation, out.final) == ("low_confidence", policy.ESCALATE)
    out = answer.finalize(with_(confidence=0.3, action_class="escalate"), RETURNED)
    assert out.violation is None
    assert out.final == {"root_cause": "disk_full_deleted_open", "action_class": "escalate"}


def test_policy_table_is_the_one_the_corpus_was_built_with():
    assert policy.ALLOWED == EXPECTED_ACTION


def test_report_tool_schema_fits_nova():
    """Nova accepts only type, properties and required at the top level (decision M2)."""
    spec = tools.report_input_schema()
    assert set(spec) == {"type", "properties", "required"}
    assert spec["properties"]["root_cause"]["enum"] == answer.schema()["properties"]["root_cause"]["enum"]
