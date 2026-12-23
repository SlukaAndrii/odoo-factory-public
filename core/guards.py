"""Risk and size guard on a diff. Generic engine; the rules come from the adapter.

Rule file (TOML), one [[rule]] per risk:
    id = "migration"
    paths = ["*/migrations/*"]          # any changed path matching -> stop
    deleted_paths = ["*/tests/*"]       # only deleted files matching -> stop
    added_regex = ["@unittest\\.skip"]  # an added line matching -> stop
    removed_regex = ["def test_"]       # a removed line matching -> stop
    in_paths = ["*.py"]                 # limit the regex rules to these paths
    not_in_paths = ["*/tests/*"]        # ... except these

Private terms (names that must never reach a commit) are not in any file of this repository: they
come from a list on the host, by default the one the global git hooks use. A match stops the task;
the reason names the file but never the pattern, since reasons are written to the tracker.
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Callable, Iterable

from . import policy


@dataclass
class FileChange:
    status: str               # A, M, D, R
    path: str                 # inside its repository
    added: int = 0
    removed: int = 0
    added_lines: list[str] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)
    repo: str = "repo"
    binary: bool = False      # git sees binary content: no lines, nothing for the regex rules

    @property
    def where(self) -> str:
        return self.path if self.repo == "repo" else f"{self.repo}:{self.path}"


@dataclass(frozen=True)
class Module:
    name: str                 # what the test runner gets (-i, test tags)
    path: str                 # directory inside the repository, may contain "/"
    repo: str = "repo"


@dataclass
class GuardResult:
    ok: bool
    reasons: list[str]
    changed_lines: int
    modules: list[Module]
    repos: list[str] = field(default_factory=list)
    waived: list[str] = field(default_factory=list)   # rule hits a policy exception lifted

    def to_dict(self) -> dict:
        return {"ok": self.ok, "reasons": self.reasons, "changed_lines": self.changed_lines,
                "modules": [asdict(m) for m in self.modules], "repos": self.repos,
                "waived": self.waived}


DENYLIST_ENV = "FACTORY_DENYLIST"
DEFAULT_DENYLIST = "~/.config/git/denylist.txt"


def private_rule(path: str | None = None) -> dict | None:
    """One case-insensitive regex per line, `#` comments; None when the list is absent or empty."""
    p = Path(os.path.expanduser(path or os.environ.get(DENYLIST_ENV) or DEFAULT_DENYLIST))
    if not p.is_file():
        return None
    pats = [ln.strip() for ln in p.read_text().splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]
    return {"id": "private_terms", "private": True, "regex": [f"(?i){x}" for x in pats]} if pats else None


def private_hits(rule: dict | None, where: str, texts: Iterable[str]) -> list[str]:
    if not rule:
        return []
    if any(re.search(rx, t) for t in texts for rx in rule["regex"]):
        return [f"{rule['id']}: {where} (pattern not shown)"]
    return []


def load_rules(path: Path) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def _match(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch(path, p) for p in patterns)


def _hits(rule: dict, ch: FileChange, scope: list[str]) -> bool:
    """Would this rule stop this change? (Used to record a waiver only where one was needed.)"""
    if _match(ch.path, rule.get("paths", [])):
        return True
    if ch.status == "D" and _match(ch.path, rule.get("deleted_paths", [])):
        return True
    if not _match(ch.path, scope) or _match(ch.path, rule.get("not_in_paths", [])):
        return False
    return any(re.search(rx, ln) for rx in rule.get("added_regex", []) for ln in ch.added_lines) or \
        any(re.search(rx, ln) for rx in rule.get("removed_regex", []) for ln in ch.removed_lines)


def check(changes: list[FileChange], rules: dict,
          modules_of: Callable[[str, list[str]], tuple[list[Module], list[str]]],
          extra_checks: Iterable[Callable[[list[FileChange]], list[str]]] = (),
          max_changed_lines: int = 600, max_modules: int = 3, max_repos: int = 3,
          exceptions: list[dict] | None = None) -> GuardResult:
    """`changes` from every repository of the task; `modules_of(repo, paths)` comes from the adapter.

    Size is the sum over all repositories; modules are counted as (repository, path) pairs.
    """
    reasons: list[str] = []
    waived: list[str] = []
    private = rules.get("private")
    for ch in changes:     # every file, every path: tests and docs included
        reasons += private_hits(private, ch.where, [ch.path, *ch.added_lines])
    for rule in rules.get("rule", []):
        rid = rule["id"]
        scope = rule.get("in_paths", ["*"])
        for ch in changes:
            w = policy.waiver(exceptions or [], rid, ch.repo, ch.path)
            if w and _hits(rule, ch, scope):
                waived.append(f"{rid}: {ch.where} (exception by {w['approved_by']} until {w['expires']})")
                continue
            if _match(ch.path, rule.get("paths", [])):
                reasons.append(f"{rid}: {ch.where}")
                continue
            if rule.get("binary") and ch.binary and _match(ch.path, scope) \
                    and not _match(ch.path, rule.get("not_in_paths", [])):
                reasons.append(f"{rid}: {ch.where} (binary content the rules cannot read)")
                continue
            if ch.status == "D" and _match(ch.path, rule.get("deleted_paths", [])):
                reasons.append(f"{rid}: deleted {ch.where}")
                continue
            if not _match(ch.path, scope) or _match(ch.path, rule.get("not_in_paths", [])):
                continue
            for rx in rule.get("added_regex", []):
                if any(re.search(rx, line) for line in ch.added_lines):
                    reasons.append(f"{rid}: {ch.where} adds /{rx}/")
            for rx in rule.get("removed_regex", []):
                if any(re.search(rx, line) for line in ch.removed_lines):
                    reasons.append(f"{rid}: {ch.where} removes /{rx}/")
    for extra in extra_checks:
        reasons.extend(extra(changes))

    size_ignore = rules.get("size", {}).get("ignore", [])
    changed = sum(c.added + c.removed for c in changes if not _match(c.path, size_ignore))
    if changed > max_changed_lines:
        reasons.append(f"size: {changed} changed lines > {max_changed_lines}")
    repos = sorted({c.repo for c in changes})
    if len(repos) > max_repos:
        reasons.append(f"size: {len(repos)} repositories > {max_repos}")
    modules: dict[tuple[str, str], Module] = {}
    allowed_outside = rules.get("outside_modules", {}).get("allow", [])
    for repo in repos:
        mods, outside = modules_of(repo, [c.path for c in changes if c.repo == repo])
        for m in mods:
            modules[(m.repo, m.path)] = m
        for path in outside:
            if not _match(path, allowed_outside):
                reasons.append(f"outside_modules: {path if repo == 'repo' else f'{repo}:{path}'}")
    if len(modules) > max_modules:
        reasons.append(f"size: {len(modules)} modules > {max_modules}")
    by_name: dict[str, list[Module]] = {}
    for m in modules.values():
        by_name.setdefault(m.name, []).append(m)
    for name, ms in sorted(by_name.items()):
        if len(ms) > 1:   # the test runner gets names only: two such modules would merge
            reasons.append(f"module_name_clash: {name} in "
                           + ", ".join(f"{m.repo}:{m.path}" for m in sorted(ms, key=lambda m: (m.repo, m.path))))
    if not changes:
        reasons.append("empty diff")
    return GuardResult(ok=not reasons, reasons=reasons, changed_lines=changed,
                       modules=[modules[k] for k in sorted(modules)], repos=repos, waived=waived)


def hunk_lines(diff_text: str) -> tuple[list[str], list[str]]:
    """(added, removed) lines of a one-file `git diff -U0`.

    Header lines (`---`, `+++`, `index`, ...) are read only before the first `@@`: inside a hunk
    every `+`/`-` line is content, even one that reads `+++ ...` (review 19.12, B1).
    """
    added: list[str] = []
    removed: list[str] = []
    in_hunk = False
    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
        elif in_hunk and line.startswith("-"):
            removed.append(line[1:])
    return added, removed


def parse_unified(diff_text: str) -> dict[str, tuple[list[str], list[str]]]:
    """Map path -> (added, removed) from a multi-file `git diff -U0` (used for display only;
    the guard reads each file on its own through gitops.changes)."""
    out: dict[str, tuple[list[str], list[str]]] = {}
    for chunk in ("\n" + diff_text).split("\ndiff --git ")[1:]:
        header = chunk.split("\n@@", 1)[0]
        path = None
        for ln in header.split("\n"):
            if ln.startswith("+++ b/"):
                path = ln[6:].rstrip("\t")
            elif ln.startswith("--- a/") and path is None:
                path = ln[6:].rstrip("\t")
        if path:
            out[path] = hunk_lines("diff --git " + chunk)
    return out
