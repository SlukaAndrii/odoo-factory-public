"""Kill switch: read before every stage. Any reason returned means no stage starts."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path


def starts_today(runs_root: Path, today: dt.date | None = None) -> int:
    """Count task starts recorded today (runs/<task>/claim.json)."""
    today = today or dt.date.today()
    count = 0
    for claim in runs_root.glob("*/claim.json"):
        try:
            when = dt.datetime.fromisoformat(json.loads(claim.read_text())["at"])
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        if when.date() == today:
            count += 1
    return count


def stop_reason(stop_flag: Path, tracker, runs_root: Path | None = None,
                daily_starts: int | None = None, new_start: bool = False) -> str | None:
    if stop_flag.exists():
        text = stop_flag.read_text().strip()
        return f"stop flag {stop_flag.name} is set" + (f": {text}" if text else "")
    try:
        if not tracker.ping():
            return "tracker unreachable"
    except Exception as exc:  # unreachable tracker never lets a stage start
        return f"tracker unreachable: {exc}"
    if new_start and runs_root is not None and daily_starts is not None:
        if starts_today(runs_root) >= daily_starts:
            return f"daily start limit {daily_starts} reached"
    return None
