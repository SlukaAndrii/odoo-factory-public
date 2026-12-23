"""Cost per stage from `claude -p --output-format json`, and cost per accepted change.

Acceptance is a human fact: runs/<task>/outcome.json {"accepted": true|false, "by": "...", "note": "..."}.
"""
from __future__ import annotations

import json
from pathlib import Path


def record(session_json: dict | None, stage: str, wall_s: float, timed_out: bool, exit_code: int) -> dict:
    s = session_json or {}
    return {
        "stage": stage,
        "cost_usd": float(s.get("total_cost_usd") or 0.0),
        "usage": s.get("usage", {}),
        "num_turns": s.get("num_turns"),
        "duration_ms": s.get("duration_ms"),
        "subtype": s.get("subtype"),
        "is_error": bool(s.get("is_error", exit_code != 0)),
        "session_id": s.get("session_id"),
        "wall_s": round(wall_s, 1),
        "timed_out": timed_out,
        "exit_code": exit_code,
        "cost_known": "total_cost_usd" in s,
    }


def task_cost(task_dir: Path) -> tuple[float, int]:
    """Total cost of a task over all rounds and stages; second value counts stages without a cost."""
    total, unknown = 0.0, 0
    # rglob: experiment runs live one level deeper (runs/_experiments/<label>/<task>/rN/<stage>/)
    for f in task_dir.rglob("cost.json"):
        c = json.loads(f.read_text())
        total += c.get("cost_usd", 0.0)
        unknown += 0 if c.get("cost_known") else 1
    return total, unknown


def summary(runs_root: Path) -> dict:
    tasks = {}
    accepted = 0
    total = 0.0
    unknown = 0
    for task_dir in sorted(p for p in runs_root.iterdir() if p.is_dir()):
        cost, unk = task_cost(task_dir)
        outcome_f = task_dir / "outcome.json"
        outcome = json.loads(outcome_f.read_text()) if outcome_f.exists() else {}
        state_f = task_dir / "state.json"
        state = json.loads(state_f.read_text()).get("state") if state_f.exists() else None
        tasks[task_dir.name] = {"cost_usd": round(cost, 4), "state": state,
                                "accepted": outcome.get("accepted")}
        total += cost
        unknown += unk
        accepted += 1 if outcome.get("accepted") else 0
    return {
        "tasks": tasks,
        "total_cost_usd": round(total, 4),
        "accepted": accepted,
        # Everything spent, returned and rejected tasks included, divided by accepted changes.
        "cost_per_accepted_change_usd": round(total / accepted, 4) if accepted else None,
        "stages_without_cost": unknown,
    }


if __name__ == "__main__":
    import sys
    print(json.dumps(summary(Path(sys.argv[1] if len(sys.argv) > 1 else "runs")), indent=2))
