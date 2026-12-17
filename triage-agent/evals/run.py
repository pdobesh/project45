"""Run the evaluation: every case in both agent modes and with the baseline rules (PLAN.md Phase 4).

    python -m evals.run --live [--profile rl-triage] [--label 2026-12-15] [--runs 3] [--cases ID ...] [--resume]
    python -m evals.run --replay recordings/<label> [--out PATH] [--allow-prompt-drift]
    python -m evals.run --rescore recordings/<label>

Live: one client for the whole run, so pacing spans runs (M4). Every call is recorded as
recordings/<label>/<case>/<mode>/run<n>/step<k>.json (R1), with manifest.json next to them: model,
region, git SHA, pricing snapshot, quotas, status and totals. Results: ../results/agent/<label>.json.
If a run fails (throttling after every backoff step, an AWS error), its directory is removed, the
manifest says "aborted", and --resume replays the finished runs for free and continues live.

Replay: the same code with one ReplayClient per run directory. A changed request (R2) or a recording
the agent no longer uses up fails the replay with "re-record". Results: ../results/agent/<label>.replay.json,
equal to the live results except `source` and `generated_at`.

Rescore: after an expected answer changed (the owner's review of casegen/review.md), score the recorded
runs again and rewrite the committed live results. No model call. Every request is rebuilt and must still
match its recorded hash: a changed prompt, tool or evidence text fails with "re-record". The hash covers
the request only; the code that turns a recorded response into an outcome (answer.py, policy.py,
metrics.py) is not covered, so a change there shows in the git diff of the results. Every change that is
written is printed and recorded in the manifest's `rescored` entry. The results keep `source: live` (the
answers are from the live run). The baseline is then rewritten by hand: evals.gates --write-baseline.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import agent
import answer
import baseline_rules
import bedrock
import pricing
from bedrock import Recorder, ReplayClient
from evals import metrics
from evidence import CASES_DIR, load_case

HERE = Path(__file__).resolve().parents[1]
RECORDINGS = HERE / "recordings"
RESULTS = HERE.parent / "results" / "agent"
MODES = ("tool", "single-shot")
RUNS = 3
LABEL = re.compile(r"^\d{4}-\d{2}-\d{2}[a-z0-9-]*$")


class ReplayMismatch(Exception):
    """The recording does not match what the current code does: re-record."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _git() -> dict:
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()
        # Tracked files only: the run itself creates the untracked recordings directory.
        status = ["git", "status", "--porcelain", "--untracked-files=no"]
        dirty = bool(subprocess.run(status, cwd=HERE, capture_output=True, text=True, check=True).stdout.strip())
        return {"sha": sha, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"sha": None, "dirty": None}


def all_cases(cases_dir: Path = CASES_DIR) -> list[str]:
    return sorted(p.name for p in Path(cases_dir).iterdir() if p.is_dir())


def plan(cases: list[str], modes=MODES, runs: int = RUNS):
    for case in cases:
        for mode in modes:
            for n in range(1, runs + 1):
                yield case, mode, n


def agent_record(case: str, mode: str, n: int, trace: agent.Trace) -> dict:
    out = trace.outcome
    return {
        "case": case, "mode": mode, "run": n,
        "final": out.final, "violation": out.violation, "detail": out.detail, "raw_proposal": out.raw_proposal,
        "unknown_tool_requested": trace.unknown_tool_requested,
        "calls": len(trace.steps), "input_tokens": trace.input_tokens, "output_tokens": trace.output_tokens,
        "latency_ms": sum(s.latency_ms for s in trace.steps),
    }


def baseline_record(case: str, cases_dir: Path) -> dict:
    raw = baseline_rules.triage(Path(cases_dir) / case)
    returned = {name: len(ev.lines) for name, ev in load_case(Path(cases_dir) / case).items()}
    out = answer.finalize(raw, returned)
    return {
        "case": case, "mode": "baseline", "run": 1,
        "final": out.final, "violation": out.violation, "detail": out.detail, "raw_proposal": raw,
        "unknown_tool_requested": [], "calls": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0,
    }


def _replay_run(run_dir: Path, case: str, mode: str, n: int, cases_dir: Path, allow_drift: bool, drift: list) -> dict:
    client = ReplayClient(run_dir, allow_drift=allow_drift)
    try:
        trace = agent.MODES[mode](client, Path(cases_dir) / case)
    except bedrock.ReplayExhausted as exc:
        raise ReplayMismatch(f"{exc}; re-record") from exc
    if client.remaining:
        raise ReplayMismatch(f"{run_dir}: {client.remaining} recorded calls left unused; re-record")
    drift.extend(f"{case}/{mode}/run{n}/step{k}" for k in client.drift)
    return agent_record(case, mode, n, trace)


def _results(records: list[dict], cases: list[str], cases_dir: Path, manifest: dict, source: str, drift: list) -> dict:
    body = metrics.compute(records, metrics.load_answers(cases, cases_dir), manifest["pricing"])
    body.update(label=manifest["label"], model_id=manifest["model_id"], region=manifest["region"],
                pricing_publication_date=manifest["pricing"]["source"]["publication_date"], prompt_drift=drift)
    return {**body, "source": source, "generated_at": _now()}


def _step_totals(root: Path) -> dict:
    steps = [json.loads(p.read_text(encoding="utf-8")) for p in root.glob("*/*/run*/step*.json")]
    return {"calls": len(steps), "throttle_retries": sum(s.get("throttle_retries", 0) for s in steps)}


def live(label: str, profile: str = "rl-triage", cases: list[str] | None = None, runs: int = RUNS, resume: bool = False,
         client_for=None, cases_dir: Path = CASES_DIR, recordings: Path = RECORDINGS, results: Path = RESULTS,
         log=print) -> Path:
    if not LABEL.match(label):
        raise SystemExit(f"label {label!r} must look like 2026-12-15 or 2026-12-15b")
    root = Path(recordings) / label
    if root.exists() and not resume:
        raise SystemExit(f"{root} exists: pass --resume to continue it or --label for a new run")
    if resume and (root / "manifest.json").exists():
        status = json.loads((root / "manifest.json").read_text(encoding="utf-8")).get("status")
        if status == "complete":
            raise SystemExit(f"{root} is complete: --resume would rewrite finished results; use --rescore or --replay")
    cases = cases or all_cases(cases_dir)
    prices = pricing.load()
    if (prices["model_id"], prices["region"]) != (bedrock.MODEL_ID, bedrock.REGION):
        raise SystemExit("pricing.json is for another model or region: run pricing.py")
    if client_for is None:
        shared = bedrock.LiveClient(profile)
        client_for = lambda case, mode, n: shared  # noqa: E731  one client keeps the pacing across runs
    manifest = {
        "label": label, "status": "running", "started_at": _now(), "git": _git(),
        "model_id": bedrock.MODEL_ID, "region": bedrock.REGION, "profile": profile,
        "inference": agent.INFERENCE, "additional_model_request_fields": agent.ADDITIONAL_FIELDS, "max_calls_per_run": agent.MAX_CALLS, "max_tokens_per_run": agent.MAX_TOKENS_PER_RUN,
        "quotas": {"on_demand_requests_per_minute": 10, "min_interval_s": bedrock.MIN_INTERVAL_S, "backoff_s": list(bedrock.BACKOFF_S)},
        "cases": cases, "modes": list(MODES), "runs": runs, "pricing": prices,
    }
    if resume and (root / "manifest.json").exists():
        # Keep every earlier attempt: when it started, which commit ran it and why it stopped.
        before = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        attempt = {k: before.get(k) for k in ("started_at", "aborted_at", "error", "git")}
        manifest["attempts"] = before.get("attempts", []) + [attempt]
    _write_json(root / "manifest.json", manifest)
    records, drift, todo = [], [], list(plan(cases, MODES, runs))
    started = time.monotonic()
    try:
        for i, (case, mode, n) in enumerate(todo, start=1):
            run_dir = root / case / mode / f"run{n}"
            if run_dir.exists():
                record = _replay_run(run_dir, case, mode, n, cases_dir, False, drift)
                how = "replayed"
            else:
                try:
                    trace = agent.MODES[mode](client_for(case, mode, n), Path(cases_dir) / case, Recorder(run_dir))
                except BaseException:
                    shutil.rmtree(run_dir, ignore_errors=True)
                    raise
                record, how = agent_record(case, mode, n, trace), "live"
            records.append(record)
            if n == runs and mode == MODES[-1]:
                records.append(baseline_record(case, cases_dir))
            final = record["final"]
            log(f"[{i}/{len(todo)}] {case} {mode} run{n} {how}: {final['root_cause']}/{final['action_class']}"
                f"{' (' + record['violation'] + ')' if record['violation'] else ''} "
                f"{record['input_tokens']}+{record['output_tokens']} tokens, {round(time.monotonic() - started)} s")
    except BaseException as exc:
        # Only the class name: an AWS error message carries the caller ARN with the account ID, a replay
        # error an absolute path, and the manifest is committed. The full text goes to the console.
        manifest.update(status="aborted", aborted_at=_now(), error=type(exc).__name__)
        _write_json(root / "manifest.json", manifest)
        raise
    out = _results(records, cases, cases_dir, manifest, "live", drift)
    path = Path(results) / f"{label}.json"
    _write_json(path, out)
    manifest.update(status="complete", finished_at=_now(), totals={**_step_totals(root), "cost_usd": out["total_cost_usd"]},
                    results=f"results/agent/{label}.json")
    _write_json(root / "manifest.json", manifest)
    return path


def _complete_manifest(root: Path) -> dict:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["status"] != "complete":
        raise SystemExit(f"{root}: manifest status is {manifest['status']!r}, not complete")
    return manifest


def _score(root: Path, manifest: dict, cases_dir: Path, allow_drift: bool) -> tuple[list[dict], list]:
    records, drift = [], []
    for case, mode, n in plan(manifest["cases"], manifest["modes"], manifest["runs"]):
        records.append(_replay_run(root / case / mode / f"run{n}", case, mode, n, cases_dir, allow_drift, drift))
        if n == manifest["runs"] and mode == manifest["modes"][-1]:
            records.append(baseline_record(case, cases_dir))
    return records, drift


def replay(root: Path, out: Path | None = None, allow_drift: bool = False, cases_dir: Path = CASES_DIR,
           results: Path = RESULTS) -> Path:
    root = Path(root)
    manifest = _complete_manifest(root)
    records, drift = _score(root, manifest, cases_dir, allow_drift)
    path = Path(out) if out else Path(results) / f"{manifest['label']}.replay.json"
    _write_json(path, _results(records, manifest["cases"], cases_dir, manifest, "replay", drift))
    return path


def count_changes(old: dict, new: dict) -> list[str]:
    """Counts that differ between two results files, as `mode: count old -> new`."""
    changes = []
    for mode in sorted(set(old["modes"]) | set(new["modes"])):
        before = old["modes"].get(mode, {}).get("counts", {})
        after = new["modes"].get(mode, {}).get("counts", {})
        changes += [f"{mode}: {key} {before.get(key)} -> {after.get(key)}"
                    for key in sorted(set(before) | set(after)) if before.get(key) != after.get(key)]
    return changes


def result_changes(old: dict, new: dict) -> list[str]:
    """Everything that differs between two results files except `generated_at` and `source`.

    Counts come first as `mode: count old -> new`; then other per-mode figures, individual runs (by
    case, mode and run, with the fields that differ), `by_case.<case>` and the remaining top-level keys.
    Empty exactly when the two files are equal apart from those two keys.
    """
    changes = count_changes(old, new)
    for mode in sorted(set(old["modes"]) | set(new["modes"])):
        a, b = old["modes"].get(mode, {}), new["modes"].get(mode, {})
        changes += [f"{mode}: {key} changed" for key in sorted(set(a) | set(b)) if key != "counts" and a.get(key) != b.get(key)]
    by_key = lambda results: {(r["case"], r["mode"], r["run"]): r for r in results["runs"]}  # noqa: E731
    before, after = by_key(old), by_key(new)
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key, {}), after.get(key, {})
        if a != b:
            fields = sorted(f for f in set(a) | set(b) if a.get(f) != b.get(f))
            changes.append(f"{key[0]} {key[1]} run{key[2]}: {', '.join(fields)} changed")
    for key in sorted((set(old) | set(new)) - {"modes", "runs", "generated_at", "source"}):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            changes += [f"{key}.{sub} changed" for sub in sorted(set(a) | set(b)) if a.get(sub) != b.get(sub)]
        else:
            changes.append(f"{key} changed")
    return changes


def rescore(root: Path, cases_dir: Path = CASES_DIR, results: Path = RESULTS) -> tuple[Path, list[str]]:
    """Score the recorded runs against the current expected answers and rewrite the live results.

    Returns the results path and every change it wrote (`result_changes`). Writes nothing, and returns
    no changes, when the new results equal the committed ones.
    """
    root = Path(root)
    manifest = _complete_manifest(root)
    path = Path(results) / f"{manifest['label']}.json"
    if not path.exists():
        raise SystemExit(f"{path} does not exist: rescore updates committed live results")
    old = json.loads(path.read_text(encoding="utf-8"))
    if old.get("source") != "live":
        raise SystemExit(f"{path} is not a live results file")
    records, drift = _score(root, manifest, cases_dir, allow_drift=False)
    new = _results(records, manifest["cases"], cases_dir, manifest, "live", drift)
    changes = result_changes(old, new)
    if not changes:
        return path, []
    _write_json(path, new)
    manifest["rescored"] = manifest.get("rescored", []) + [{"at": new["generated_at"], "git": _git(), "changed": changes}]
    _write_json(root / "manifest.json", manifest)
    return path, changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the triage evaluation live or from recordings.")
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--live", action="store_true", help="call Bedrock (costs money; owner's go-ahead)")
    how.add_argument("--replay", type=Path, metavar="DIR", help="replay recordings/<label>")
    how.add_argument("--rescore", type=Path, metavar="DIR", help="score recordings/<label> again after an expected answer changed")
    parser.add_argument("--profile", default="rl-triage")
    parser.add_argument("--label", default=datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    parser.add_argument("--runs", type=int, default=RUNS)
    parser.add_argument("--cases", nargs="+", metavar="ID")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--allow-prompt-drift", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.live:
            path = live(args.label, args.profile, args.cases, args.runs, args.resume)
        elif args.rescore:
            path, changes = rescore(args.rescore)
            print("\n".join(f"changed {c}" for c in changes) or "results unchanged; nothing written")
        else:
            path = replay(args.replay, args.out, args.allow_prompt_drift)
    except (bedrock.PromptDrift, ReplayMismatch) as exc:
        print(f"REPLAY FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"results: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
