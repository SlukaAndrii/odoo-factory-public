"""Flakiness of the checks on unchanged code (course checklist 7.3). No LLM, no cost.

    python3 -m core.flaky replay-03-fix --runs 10

Takes the sha the task's last run pushed (or --sha), then runs the module tests and the hidden
tests N times on exactly that code, each time in a fresh workspace, and reports how often the
result changed. A check that is not stable on unchanged code cannot be trusted to judge a change.
Writes runs/_flaky/<task>/report.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import gitops
from .config import Config
from .dispatcher import load_adapter
from .runs import now


def summarize(runs: list[dict]) -> dict:
    """Run-level and per-hidden-test stability from the raw run records."""
    n = len(runs)
    bad_runs = [r["i"] for r in runs if not (r["tests_passed"] and r["holdouts_passed"])]
    outcomes: dict[str, set] = {}
    for r in runs:
        for t, ok in r["holdouts"].items():
            outcomes.setdefault(t, set()).add(ok)
    unstable = sorted(t for t, v in outcomes.items() if len(v) > 1)
    always_failing = sorted(t for t, v in outcomes.items() if v == {False})
    return {"runs": n, "runs_with_a_failure": len(bad_runs), "failed_runs": bad_runs,
            "flake_rate": (len(bad_runs) / n) if n else None,
            "unstable_hidden_tests": unstable, "always_failing_hidden_tests": always_failing,
            "test_counts": sorted({r["tests_run"] for r in runs}),
            "seconds_per_run": round(sum(r["seconds"] for r in runs) / n, 1) if n else None}


def measure(task_id: str, n: int, sha: str | None = None, root: Path = Path(".")) -> dict:
    cfg = Config.load(root)
    ad = load_adapter(cfg)
    task = ad.tracker.get(task_id)
    r = task.repos[0]
    work = cfg.path("work") / task_id / r.name
    clone, pushed = work / "clone", work / "pushed.git"
    if sha is None:
        state = json.loads((cfg.path("runs") / task_id / "state.json").read_text())
        sha = (state.get("shas") or {}).get(r.name)
        if not sha:
            raise SystemExit(f"{task_id}: no pushed sha in its last run; pass --sha")
    changes = gitops.changes(clone, r.base, sha, r.name)
    modules, _ = ad.modules_of(r.name, clone, sha)([c.path for c in changes])
    out = cfg.path("runs") / "_flaky" / task_id
    out.mkdir(parents=True, exist_ok=True)
    L = cfg.limits
    records = []
    for i in range(1, n + 1):
        t0 = time.monotonic()
        h = ad.workspace.start(task, f"{task_id}-flaky-{i}", {r.name: (pushed, sha)}, {}, out / f"run{i}" / "out")
        try:
            rep = ad.run_tests(ad.workspace, h, modules, {r.name: sha}, L["test_wall_s"])
            hold = ad.run_holdouts(ad.workspace, h, task, modules, {r.name: sha}, L["holdout_wall_s"])
        finally:
            ad.workspace.stop(h)
        rec = {"i": i, "seconds": round(time.monotonic() - t0, 1),
               "tests_passed": bool(rep.passed and rep.built_sha == {r.name: sha}),
               "tests_run": rep.run, "tests_failed": rep.failed, "tests_errors": rep.errors,
               "holdouts": {k: bool(v) for k, v in hold.items()},
               "holdouts_passed": bool(hold) and "holdout-run" not in hold and all(hold.values())}
        records.append(rec)
        (out / f"run{i}" / "run.json").write_text(json.dumps(rec, indent=2))
        print(f"run {i}/{n}: tests {'ok' if rec['tests_passed'] else 'FAIL'} ({rep.run}), "
              f"holdouts {sum(rec['holdouts'].values())}/{len(rec['holdouts'])}, {rec['seconds']} s",
              file=sys.stderr)
    report = {"at": now(), "task": task_id, "sha": sha, "modules": [m.name for m in modules],
              **summarize(records), "records": records}
    (out / "report.json").write_text(json.dumps(report, indent=2))
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="flaky")
    ap.add_argument("task_id")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--sha")
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    rep = measure(a.task_id, a.runs, a.sha, Path(a.root))
    print(json.dumps({k: v for k, v in rep.items() if k != "records"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
