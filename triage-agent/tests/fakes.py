"""Scripted stand-ins for Bedrock, so the agent loop runs without AWS."""

from __future__ import annotations

import copy

from bedrock import Call, request_sha256


def tool_use(name: str, input: object = None, use_id: str | None = None) -> dict:
    return {"toolUse": {"toolUseId": use_id or f"tu-{name}", "name": name, "input": {} if input is None else input}}


def report(root_cause="disk_full_deleted_open", action_class="runbook_step", refs=None, confidence=0.9,
           proposal="Deleted log still held open; follow the runbook.") -> dict:
    refs = [{"tool": "node_disk", "lines": [8]}] if refs is None else refs
    body = {"root_cause": root_cause, "confidence": confidence, "evidence_refs": refs,
            "action_class": action_class, "proposal": proposal}
    return tool_use("report_triage", body, "tu-report")


def response(*blocks: dict, stop: str = "tool_use", text: str | None = None, inp: int = 1000, out: int = 50) -> dict:
    content = ([{"text": text}] if text else []) + list(blocks)
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop,
        "usage": {"inputTokens": inp, "outputTokens": out, "totalTokens": inp + out},
        "metrics": {"latencyMs": 400},
    }


class Scripted:
    """Returns the scripted responses in order and keeps a copy of every request."""

    def __init__(self, responses: list[dict]):
        self.responses = list(responses)
        self.requests: list[dict] = []

    def converse(self, request: dict) -> Call:
        self.requests.append(copy.deepcopy(request))
        if not self.responses:
            raise AssertionError("the agent made more calls than scripted")
        return Call(self.responses.pop(0), 400, request_sha256(request), "2026-12-14T00:00:00Z")
