"""Switch one mechanism off and see what gets through (course checklist 9.3).

    python3 -m core.experiment replay-03-bad --off holdouts --label no-holdouts
    python3 -m core.experiment replay-03-bad --off holdouts --off reviews --label tests-only

The run goes to runs/_experiments/<label>/<task>/ and never touches the task's state in the
tracker or its real proof pack; factory.toml is not changed. Switches: holdouts, reviews,
review:<pass>. The result line says what the factory would have decided without them.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Config
from .dispatcher import EXPERIMENT_SWITCHES, Dispatcher, load_adapter
from .runs import now


class MemoryTracker:
    """Reads tasks from the real tracker; keeps every write in memory."""

    def __init__(self, real):
        self.real = real
        self.notes: list[str] = []
        self.states: list[str] = []

    def get(self, task_id):
        return self.real.get(task_id)

    def ping(self):
        return True

    def claim(self, task):
        self.states.append("In Progress")

    def note(self, task, text):
        self.notes.append(text)

    def set_state(self, task, state):
        self.states.append(state)


def run(task_id: str, off: list[str], label: str, root: Path = Path(".")) -> dict:
    cfg = Config.load(root)
    ad = load_adapter(cfg)
    task = ad.tracker.get(task_id)
    out = cfg.path("runs") / "_experiments" / label
    d = Dispatcher(cfg, ad, disabled=frozenset(off), runs_dir=out,
                   work_dir=cfg.path("work") / "_experiments" / label, run_prefix=f"x-{label}-")
    d.tracker = MemoryTracker(ad.tracker)
    result = d.run_task(task)
    ev_f = out / task_id / "evidence.json"
    ev = json.loads(ev_f.read_text()) if ev_f.exists() else {}
    summary = {"at": now(), "task": task_id, "off": sorted(off), "result": result,
               "verdict": "ACCEPTED BY CHECKS" if result == "review" else "BLOCKED",
               "reason": (d.tracker.notes[-1] if d.tracker.notes else ""),
               "missing": (ev.get("decision") or {}).get("missing", [])}
    (out / task_id / "experiment.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="experiment")
    ap.add_argument("task_id")
    ap.add_argument("--off", action="append", required=True, choices=sorted(EXPERIMENT_SWITCHES))
    ap.add_argument("--label", required=True)
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    print(json.dumps(run(a.task_id, a.off, a.label, Path(a.root)), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
