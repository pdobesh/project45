"""The tools the model may call: five read-only evidence tools and report_triage.

Every evidence tool takes no input and returns the prepared evidence (evidence.py: redacted,
truncated, numbered) of the current case. Nothing else is reachable: no commands, no files, no
network, no write. A request for any other tool name ends the run as escalate (agent.py).

`EvidenceTools.returned` records which tools were returned and how many lines each had, which is
what the evidence-reference check (decision E3) compares the answer against.
"""

from __future__ import annotations

from pathlib import Path

import answer
from evidence import PROFILES, load_case

REPORT = "report_triage"

DESCRIPTIONS = {
    "node_disk": "Disk usage of the node: df, inode use, du of /var/lib, and files that are deleted but still held open (lsof +L1).",
    "node_kernel": "Kernel log of the node for the last three hours (journalctl -k), including OOM killer messages.",
    "k8s_workload": "Pods on the node in the affected namespace, node conditions, one pod in detail, and recent events.",
    "k8s_release": "Deployments, ReplicaSets, Flux kustomization status, recent commits to the GitOps repository and the latest diff.",
    "backup_status": "The database backup CronJob, its recent jobs, the newest backup objects in S3 and the log of the latest job.",
}
REPORT_DESCRIPTION = "Report the final triage answer. Call it exactly once, as the last step."


class UnknownTool(Exception):
    pass


def report_input_schema() -> dict:
    """Nova accepts only type, properties and required at the top level of a tool input schema
    (decision M2), so the conditional rule of schema.json stays on our side."""
    full = answer.schema()
    return {"type": "object", "properties": full["properties"], "required": full["required"]}


def report_spec() -> dict:
    return {"toolSpec": {"name": REPORT, "description": REPORT_DESCRIPTION, "inputSchema": {"json": report_input_schema()}}}


def evidence_specs() -> list[dict]:
    empty = {"type": "object", "properties": {}}
    return [{"toolSpec": {"name": p, "description": DESCRIPTIONS[p], "inputSchema": {"json": empty}}} for p in PROFILES]


class EvidenceTools:
    """Serves the evidence of one case and remembers what was served."""

    def __init__(self, case_dir: Path):
        self._evidence = load_case(case_dir)
        self.returned: dict[str, int] = {}
        self.calls: list[str] = []

    def run(self, name: str) -> str:
        if name not in self._evidence:
            raise UnknownTool(name)
        ev = self._evidence[name]
        self.returned[name] = len(ev.lines)
        self.calls.append(name)
        return ev.text

    def all_sections(self) -> str:
        """All five evidence texts at once, for single-shot mode."""
        parts = []
        for name in PROFILES:
            parts.append(f'<evidence tool="{name}">\n{self.run(name)}\n</evidence>')
        return "\n\n".join(parts)
