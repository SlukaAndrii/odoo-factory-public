"""Odoo 19 adapter. Replaceable: an adapter for another stack implements the same surface."""
from __future__ import annotations

import ast
import shlex
from pathlib import Path

from core import gitops
from core.evidence import TestReport
from core.filetracker import FileTracker
from core.guards import Module
from core.interfaces import Task

from . import lint as _lint
from . import test_module as tm
from .instance import DockerWorkspace

HERE = Path(__file__).parent


class OdooAdapter:
    rules_path = HERE / "risk_paths.toml"

    def __init__(self, cfg, workspace=None, tracker=None):
        self.cfg = cfg
        self.workspace = workspace or DockerWorkspace(cfg, deps_dir=cfg.path("work") / "deps")
        self.tracker = tracker or FileTracker(cfg.root, cfg.path("store"))

    # guard hooks ----------------------------------------------------------------------------
    def modules_of(self, repo: str, clone: Path, head: str):
        """A module is the nearest directory above a changed path that holds `__manifest__.py`,
        at any depth (`addons/sub/my_module/...`). Its name is the directory name."""
        seen: dict[str, bool] = {}

        def is_module(d: str) -> bool:
            if d not in seen:
                seen[d] = (gitops.show(clone, head, f"{d}/__manifest__.py") is not None
                           or gitops.show(clone, "HEAD", f"{d}/__manifest__.py") is not None)
            return seen[d]

        def split(paths: list[str]) -> tuple[list[Module], list[str]]:
            mods: dict[str, Module] = {}
            outside = []
            for p in paths:
                parts = p.split("/")[:-1]
                d = next(("/".join(parts[:i]) for i in range(len(parts), 0, -1)
                          if is_module("/".join(parts[:i]))), None)
                if d is None:
                    outside.append(p)
                else:
                    mods[d] = Module(name=d.rsplit("/", 1)[-1], path=d, repo=repo)
            return [mods[k] for k in sorted(mods)], outside
        return split

    def extra_checks(self, repo: str, clone: Path, base: str, head: str):
        def manifest_depends(changes) -> list[str]:
            out = []
            for ch in changes:
                if not ch.path.endswith("/__manifest__.py"):
                    continue
                old_src = gitops.show(clone, base, ch.path)
                new_src = gitops.show(clone, head, ch.path)
                old, new = _depends(old_src), _depends(new_src)
                if old is not None and new != old:
                    out.append(f"manifest_depends: {ch.where} {sorted(old)} -> {sorted(new or [])}")
                # Python and system packages: a new or changed entry needs its owner (course 5.4),
                # also in a brand-new module.
                old_ext, new_ext = _external(old_src), _external(new_src)
                if new_ext is not None and new_ext != (old_ext or {}):
                    out.append(f"manifest_external_dependencies: {ch.where} {old_ext or {}} -> {new_ext}")
            return out
        def tests_layout(changes) -> list[str]:
            """Hidden tests are written into the module's tests/ and imported from its
            __init__.py, in the same process as the agent's code (review 19.12, B4). Keep that
            package plain: no sub-packages (a package shadows a same-named hidden test file) and
            an __init__.py that only imports its own test files."""
            out = []
            for ch in changes:
                parts = ch.path.split("/")
                if "tests" not in parts[:-1] or ch.status == "D":
                    continue
                rest = parts[parts.index("tests") + 1:]
                if len(rest) > 1 and rest[-1].endswith(".py"):
                    out.append(f"tests_layout: {ch.where} (no packages inside tests/)")
                elif rest == ["__init__.py"]:
                    src = gitops.show(clone, head, ch.path) or ""
                    if not _plain_tests_init(src):
                        out.append(f"tests_layout: {ch.where} (only `from . import <test file>` lines)")
            return out
        return [manifest_depends, tests_layout]

    # stages ---------------------------------------------------------------------------------
    def lint(self, ws, h, modules: list[Module]) -> tuple[bool, str]:
        return _lint.run(ws, h, [f"/work/{m.repo}/{m.path}" for m in modules])

    def _odoo(self, ws, h, modules: list[Module], repos: list[str], timeout, tags=None,
              name="tests") -> tuple[str, Path]:
        # /deps/<repo>: other addon repositories the task depends on (replay/corpus.toml deps)
        dirs = tm.addons_dirs(modules, repos)
        argv = tm.odoo_argv(sorted({m.name for m in modules}), f"t_{name}", tm.ADDONS, tags)
        cmd = tm.shell_with_sha(argv, repos, dirs)
        res = ws.exec(h, cmd, timeout=timeout)
        log = res.stdout + res.stderr + ("\nFACTORY_TIMEOUT\n" if res.timed_out else "")
        path = h.out_dir.parent / f"{name}.log"
        path.write_text(log)
        return log, path

    def run_tests(self, ws, h, modules: list[Module], shas: dict[str, str], timeout: float) -> TestReport:
        log, path = self._odoo(ws, h, modules, sorted(shas), timeout)
        return tm.parse(log, str(path))

    def holdout_criteria(self, task: Task) -> dict[str, list[str]]:
        """Read on the host, from the store: which AC each hidden test checks."""
        out: dict[str, list[str]] = {}
        for name, f in tm.holdout_files(task.holdouts) if task.holdouts else []:
            out |= tm.test_criteria(f.read_text(), name)
        return out

    def run_holdouts(self, ws, h, task: Task, modules: list[Module], shas: dict[str, str],
                     timeout: float) -> dict[str, bool]:
        """Copy hidden tests into the clone, register them, run, report per test id.

        The result goes to the proof pack; the agent is only told which ids failed.
        """
        if not task.holdouts:
            return {}
        ids: list[str] = []
        by_name = {m.name: m for m in modules}
        hold_mods: dict[str, Module] = {}
        for name, f in tm.holdout_files(task.holdouts):
            # store/holdouts/<task>/<module name>/tests/...: placed in that module wherever it lives
            m = by_name.get(name) or Module(name, name, task.repos[0].name)
            src = f.read_text()
            ids += tm.test_ids(src, name)
            hold_mods[name] = m
            tdir = shlex.quote(f"/work/{m.repo}/{m.path}/tests")
            target = shlex.quote(f"/work/{m.repo}/{m.path}/tests/{f.name}")
            ws.exec(h, ["sh", "-c", f"mkdir -p {tdir} && cat > {target}"], stdin=src)
            # Always appended as the last line, on a line of its own: a missing final newline or
            # a later `del` in the agent's __init__.py cannot swallow the import.
            init = shlex.quote(f"/work/{m.repo}/{m.path}/tests/__init__.py")
            ws.exec(h, ["sh", "-c", f"printf '\\nfrom . import %s\\n' {shlex.quote(f.stem)} >> {init}"])
        mods = list({**by_name, **hold_mods}.values())
        log, path = self._odoo(ws, h, mods, sorted(shas), timeout,
                               tags=",".join(f"/{n}" for n in sorted(hold_mods)), name="holdouts")
        report = tm.parse(log, str(path))
        return holdout_results(report, tm.failed_tests(log), ids, shas, attributed=len(tm.FAILED.findall(log)))


def holdout_results(report: TestReport, failed: set[str], ids: list[str],
                    shas: dict[str, str], attributed: int | None = None) -> dict[str, bool]:
    """A hidden test passes only if the log proves it ran (its own start line), it did not fail,
    and the run had a trusted summary for the expected shas.

    `attributed`: FAIL/ERROR lines that name a test. When the summary counts more failures than
    that (a setUpClass error, a crash outside any test), no hidden test can be trusted to have
    passed. Otherwise one failing test does not mark the others failed (live run 19.12).
    """
    if not ids:
        return {"holdout-run": False}
    if not report.has_summary or report.built_sha != shas or report.run < len(ids):
        return {"holdout-run": False}     # the run as a whole is not trusted: a person looks
    started = set(report.started)
    unattributed = report.failed + report.errors > (len(failed) if attributed is None else attributed)
    return {i: i in started and i not in failed and not unattributed for i in ids}


def _plain_tests_init(src: str) -> bool:
    """True when every statement is `from . import name[, name]` (docstring allowed)."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return False
    for i, node in enumerate(tree.body):
        if i == 0 and isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant):
            continue
        if not (isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None
                and all(a.asname is None and a.name.isidentifier() for a in node.names)):
            return False
    return True


def _depends(src: str | None) -> set[str] | None:
    if src is None:
        return None
    try:
        return set(ast.literal_eval(src.strip()).get("depends", []))
    except (ValueError, SyntaxError, AttributeError):
        return {"<unparseable manifest>"}


def _external(src: str | None) -> dict | None:
    if src is None:
        return None
    try:
        ext = ast.literal_eval(src.strip()).get("external_dependencies", {}) or {}
        return {k: sorted(v) for k, v in ext.items()}
    except (ValueError, SyntaxError, AttributeError, TypeError):
        return {"<unparseable manifest>": []}


def make(cfg) -> OdooAdapter:
    return OdooAdapter(cfg)
