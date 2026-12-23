"""What the core needs from an adapter. Odoo today, other stacks later."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from .evidence import TestReport
from .guards import FileChange, Module

REPO_NAME = re.compile(r"^[a-z0-9_][a-z0-9_.-]{0,39}$")
DEFAULT_REPO = "repo"


@dataclass(frozen=True)
class RepoRef:
    name: str                          # directory in the workspace: /work/<name>
    origin: Path                       # bare repository the agent clones from (replay: cut at base)
    base: str                          # sha the work starts from

    def __post_init__(self):
        if not REPO_NAME.match(self.name) or self.name in {"deps", "out", "task", "src"}:
            raise ValueError(f"bad repository name: {self.name!r}")


@dataclass
class Task:
    """A task touches one or more repositories. One `origin`/`base` is the one-repo case."""
    id: str
    title: str
    spec: Path                         # store/specs/<id>/spec.md
    origin: Path | None = None         # one-repo shorthand for repos=[RepoRef("repo", origin, base)]
    base: str | None = None
    holdouts: Path | None = None       # store/holdouts/<id>/ (never mounted into Implement/Review)
    meta: dict = field(default_factory=dict)
    repos: list[RepoRef] = field(default_factory=list)
    spec_sha256: str | None = None     # SHA-256 of the spec version a person approved
    exceptions: list[dict] = field(default_factory=list)   # core/policy.py

    def __post_init__(self):
        if not self.repos:
            if self.origin is None or self.base is None:
                raise ValueError(f"task {self.id}: no repositories")
            self.repos = [RepoRef(DEFAULT_REPO, Path(self.origin), self.base)]
        names = [r.name for r in self.repos]
        if len(set(names)) != len(names):
            raise ValueError(f"task {self.id}: duplicate repository names {names}")

    @property
    def bases(self) -> dict[str, str]:
        return {r.name: r.base for r in self.repos}


@dataclass
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    wall_s: float = 0.0


class Handle(Protocol):
    out_dir: Path


class Tracker(Protocol):
    def ping(self) -> bool: ...
    def next_task(self) -> Task | None: ...
    def claim(self, task: Task) -> None: ...
    def note(self, task: Task, text: str) -> None: ...
    def set_state(self, task: Task, state: str) -> None: ...


class Workspace(Protocol):
    """One fresh, isolated environment per stage run.

    Inside it, per repository <name>: /src/<name>.git (ro) and /work/<name> (clone at its ref);
    plus /task (ro) and /out (rw). `sources` maps repository name -> (bare repo, ref).
    """
    # session=True only for a stage that runs a Claude session (sign-in, route to the model API).
    def start(self, task: Task, run_id: str, sources: dict[str, tuple[Path, str]],
              mounts: dict[str, Path], out_dir: Path) -> Handle: ...
    def exec(self, h: Handle, argv: list[str], stdin: str | None = None,
             timeout: float | None = None) -> ExecResult: ...
    def stop(self, h: Handle) -> None: ...


class Adapter(Protocol):
    rules_path: Path
    workspace: Workspace
    tracker: Tracker

    # Paths -> (modules they belong to, paths outside any module). A module path may contain
    # "/": the adapter decides what a module is; the core never reads a manifest.
    def modules_of(self, repo: str, clone: Path, head: str
                   ) -> Callable[[list[str]], tuple[list[Module], list[str]]]: ...
    def extra_checks(self, repo: str, clone: Path, base: str, head: str
                     ) -> list[Callable[[list[FileChange]], list[str]]]: ...
    def lint(self, ws: Workspace, h: Handle, modules: list[Module]) -> tuple[bool, str]: ...
    # `shas`: repository name -> sha expected in the build; the report proves what was built.
    def run_tests(self, ws: Workspace, h: Handle, modules: list[Module], shas: dict[str, str],
                  timeout: float) -> TestReport: ...
    def run_holdouts(self, ws: Workspace, h: Handle, task: Task, modules: list[Module],
                     shas: dict[str, str], timeout: float) -> dict[str, bool]: ...
    # Hidden test id -> AC ids it checks (read from the store, never from a workspace).
    def holdout_criteria(self, task: Task) -> dict[str, list[str]]: ...
