"""Fakes for testing the core without Docker or Claude: a host-directory workspace and a scripted agent."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from adapters.odoo import OdooAdapter
from core.config import Config
from core.evidence import TestReport
from core.interfaces import ExecResult


ANSWER = ".fake-final-answer.json"


def answer(h, obj: dict) -> None:
    """Scripted agent: set the session's final structured answer."""
    (h.out_dir / ANSWER).write_text(json.dumps(obj))


def sh(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True).stdout


def make_repo(path: Path, module: str = "m1") -> str:
    """Repository with one Odoo module at `module` (may be nested: a/b/m2); returns the base sha."""
    path.mkdir(parents=True)
    sh("git", "init", "-q", "-b", "19.0", cwd=path)
    sh("git", "config", "user.email", "t@t", cwd=path)
    sh("git", "config", "user.name", "t", cwd=path)
    m = path / module
    name = module.rsplit("/", 1)[-1]
    (m / "models").mkdir(parents=True)
    (m / "tests").mkdir()
    (m / "__manifest__.py").write_text(f"{{'name': '{name}', 'depends': ['stock']}}\n")
    (m / "__init__.py").write_text("from . import models\n")
    (m / "models" / "__init__.py").write_text("")
    (m / "tests" / "__init__.py").write_text(f"from . import test_{name}\n")
    (m / "tests" / f"test_{name}.py").write_text("def test_one():\n    pass\n")
    sh("git", "add", "-A", cwd=path)
    sh("git", "commit", "-q", "-m", "base", cwd=path)
    return sh("git", "rev-parse", "HEAD", cwd=path).strip()


@dataclass
class FakeHandle:
    out_dir: Path
    repos: dict[str, Path]            # repository name -> host path standing in for /work/<name>
    task_dir: Path | None

    @property
    def repo(self) -> Path:
        return self.repos.get("repo") or next(iter(self.repos.values()))


class FakeWorkspace:
    """Workspace on the host. `agent(stage, handle, prompt)` plays the Claude session."""

    def __init__(self, root: Path, agent):
        self.root = root
        self.agent = agent
        self.started: list[str] = []
        self.claude_argv: list[list[str]] = []

    def start(self, task, run_id, sources, mounts, out_dir, session=False):
        self.started.append(run_id)
        d = self.root / run_id
        if d.exists():
            shutil.rmtree(d)
        out_dir.mkdir(parents=True, exist_ok=True)
        repos = {}
        for name, (source, ref) in sources.items():
            r = d / name
            sh("git", "clone", "-q", str(source), str(r))
            target = f"origin/{ref}" if subprocess.run(
                ["git", "rev-parse", "-q", "--verify", f"origin/{ref}"], cwd=r,
                capture_output=True).returncode == 0 else ref
            sh("git", "checkout", "-q", "-B", "work", target, cwd=r)
            sh("git", "config", "user.email", "a@a", cwd=r)
            sh("git", "config", "user.name", "agent", cwd=r)
            repos[name] = r
        return FakeHandle(out_dir=out_dir, repos=repos, task_dir=mounts.get("/task"))

    def _map(self, h, a: str) -> str:
        for name in sorted(h.repos, key=len, reverse=True):
            a = a.replace(f"/work/{name}", str(h.repos[name]))
        a = a.replace("/out", str(h.out_dir))
        return a.replace("/task", str(h.task_dir)) if h.task_dir else a

    def exec(self, h, argv, stdin=None, timeout=None, env=None):
        if argv[0] == "claude":
            self.claude_argv.append(list(argv))
            stage = stdin.split("\n", 1)[0].split(": ", 1)[1]
            result = self.agent(stage, h, stdin)
            # Test-only channel for the session's final answer: the scripted agent puts its
            # structured output here; a real session returns it on stdout.
            ans = h.out_dir / ANSWER
            if ans.exists():
                result = {**result, "structured_output": json.loads(ans.read_text())}
                ans.unlink()
            return ExecResult(0, json.dumps(result), "", False, 1.0)
        p = subprocess.run([self._map(h, a) for a in argv], text=True, capture_output=True,
                           input=stdin if stdin is not None else "")
        return ExecResult(p.returncode, p.stdout, p.stderr, False, 0.1)

    def stop(self, h):
        pass


class FakeTracker:
    def __init__(self):
        self.notes, self.states = [], []

    def ping(self):
        return True

    def next_task(self):
        return None

    def claim(self, task):
        self.states.append("In Progress")

    def note(self, task, text):
        self.notes.append(text)

    def set_state(self, task, state):
        self.states.append(state)


class FakeOdooAdapter(OdooAdapter):
    """Real guard hooks of the Odoo adapter, faked lint/tests/holdouts."""

    def __init__(self, cfg: Config, workspace, holdouts_ok=True):
        super().__init__(cfg, workspace=workspace, tracker=FakeTracker())
        self.holdouts_ok = holdouts_ok
        self.tested: list = []            # modules each test run received
        self.tests_pass = True

    def lint(self, ws, h, modules):
        return True, "lint ok"

    def run_tests(self, ws, h, modules, shas, timeout):
        self.tested.append(list(modules))
        built = {n: sh("git", "rev-parse", "HEAD", cwd=r).strip() for n, r in h.repos.items()}
        return TestReport(has_summary=True, failed=0 if self.tests_pass else 1, errors=0, run=3,
                          built_sha=built)

    def run_holdouts(self, ws, h, task, modules, shas, timeout):
        ok = self.holdouts_ok(h) if callable(self.holdouts_ok) else self.holdouts_ok
        return {"m1:TestHidden.test_ac1": ok}

    holdout_map = {"m1:TestHidden.test_ac1": ["AC-1"]}

    def holdout_criteria(self, task):
        return dict(self.holdout_map)


def session_result(cost=0.5):
    return {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": cost,
            "num_turns": 7, "duration_ms": 1000, "session_id": "s", "usage": {"output_tokens": 10}}
