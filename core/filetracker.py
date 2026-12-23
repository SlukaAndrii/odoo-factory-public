"""File tracker: store/tasks/<id>.json. Used for replay (P0b), where nothing external is written.

Task file:
    {"id": "replay-03", "title": "...", "ai_ready": true, "state": "Confirmed",
     "origin": "work/replay/replay-03/origin.git", "base": "<sha>",
     "notes": [], "meta": {...}}
Several repositories: "repos": [{"name": "core", "origin": "...", "base": "<sha>"}, ...]
instead of origin/base.
States: Draft, Confirmed, In Progress, Review, Handed back, Done.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .interfaces import RepoRef, Task
from .runs import now


class FileTracker:
    def __init__(self, root: Path, store: Path):
        self.root = root
        self.store = store
        self.dir = store / "tasks"

    def ping(self) -> bool:
        return self.dir.is_dir()

    def _file(self, task_id: str) -> Path:
        return self.dir / f"{task_id}.json"

    def _load(self, task_id: str) -> dict:
        return json.loads(self._file(task_id).read_text())

    def _save(self, data: dict) -> None:
        self._file(data["id"]).write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def _task(self, d: dict) -> Task:
        holdouts = self.store / "holdouts" / d["id"]
        common = dict(id=d["id"], title=d["title"], spec=self.store / "specs" / d["id"] / "spec.md",
                      holdouts=holdouts if holdouts.is_dir() else None, meta=d.get("meta", {}),
                      spec_sha256=d.get("spec_sha256"), exceptions=d.get("exceptions", []))
        if "repos" in d:
            return Task(**common, repos=[RepoRef(r["name"], (self.root / r["origin"]).resolve(), r["base"])
                                         for r in d["repos"]])
        return Task(**common, origin=(self.root / d["origin"]).resolve(), base=d["base"])

    def get(self, task_id: str) -> Task:
        return self._task(self._load(task_id))

    def next_task(self) -> Task | None:
        for f in sorted(self.dir.glob("*.json")):
            d = json.loads(f.read_text())
            if d.get("ai_ready") and d.get("state") == "Confirmed":
                return self._task(d)
        return None

    def claim(self, task: Task) -> None:
        self.set_state(task, "In Progress")
        self.note(task, "taken by odoo-factory")

    def approve(self, task_id: str, by: str) -> str:
        """A person approves the current spec: its hash is recorded and the task is released.
        A later edit of the spec makes the approval void (the dispatcher compares hashes)."""
        d = self._load(task_id)
        digest = sha256_file(self.store / "specs" / task_id / "spec.md")
        d.update(spec_sha256=digest, ai_ready=True, state="Confirmed")
        d.setdefault("notes", []).append({"at": now(), "text": f"spec {digest[:12]} approved by {by}"})
        self._save(d)
        return digest

    def add_exception(self, task_id: str, rule: str, paths: list[str], reason: str, by: str,
                      expires: str, repo: str = "repo") -> dict:
        """A person lifts one guard rule for named paths of this task (core/policy.py)."""
        d = self._load(task_id)
        e = {"rule": rule, "repo": repo, "paths": paths, "reason": reason, "approved_by": by,
             "expires": expires, "at": now()}
        d.setdefault("exceptions", []).append(e)
        d.setdefault("notes", []).append(
            {"at": now(), "text": f"exception: {rule} lifted in {', '.join(paths)} until {expires}, by {by}"})
        self._save(d)
        return e

    def state(self, task_id: str) -> str | None:
        return self._load(task_id).get("state")

    def note(self, task: Task, text: str) -> None:
        d = self._load(task.id)
        d.setdefault("notes", []).append({"at": now(), "text": text})
        self._save(d)

    def set_state(self, task: Task, state: str) -> None:
        d = self._load(task.id)
        d["state"] = state
        self._save(d)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
