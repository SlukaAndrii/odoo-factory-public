"""runs/<task>/<round>/<stage>/ layout. This tree is the proof pack."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def stage_dir(runs_root: Path, task_id: str, round_no: int, stage: str) -> Path:
    d = runs_root / task_id / f"r{round_no}" / stage
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return path


def log_event(runs_root: Path, task_id: str, event: str, **data) -> None:
    f = runs_root / task_id / "events.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(json.dumps({"at": now(), "event": event, **data}, ensure_ascii=False) + "\n")


def set_state(runs_root: Path, task_id: str, state: str, **data) -> None:
    write_json(runs_root / task_id / "state.json", {"state": state, "at": now(), **data})
