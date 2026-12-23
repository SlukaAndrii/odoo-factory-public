"""Odoo module tests: install the changed modules on a clean database with tests on, parse the log.

Odoo 19 ends a `--stop-after-init --test-enable` run with one summary line from odoo.tests.result:
    "<n> failed, <m> error(s) of <k> tests when loading database '<db>'"
A log without that line has no summary and never passes. Failed tests are logged as
    "FAIL: TestClass.test_method" / "ERROR: TestClass.test_method"
and every test that runs first logs "Starting TestClass.test_method ...".

The code under test runs in the same process and can print anything. So the parser trusts the
summary only when it occurs exactly once, as a whole Odoo log record, and every FACTORY_SHA line
exactly once. A forged extra summary makes two of them: no summary. Silencing the real one needs
code the guard stops (rule test_tampering); hidden tests also need their own start lines.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from core.evidence import TestReport

RECORD = r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} \d+ [A-Z]+ \S+ "   # Odoo log record prefix
SUMMARY_TEXT = r"odoo\.tests\.result: (\d+) failed, (\d+) error\(s\) of (\d+) tests when loading database"
SUMMARY_ANY = re.compile(SUMMARY_TEXT)
# Odoo 19 ends every record with a space (live run 15.12): allow trailing blanks, nothing else.
SUMMARY = re.compile(RECORD + SUMMARY_TEXT + r" '[^'\n]*'[ \t]*$", re.M)
FAILED = re.compile(r"odoo\.addons\.([\w]+)\.\S*: (?:FAIL|ERROR): (?:Subtest )?([\w.]+)")
STARTED = re.compile(RECORD + r"odoo\.addons\.(\w+)\.\S*: Starting ([\w.]+) \.\.\.[ \t]*$", re.M)
CRITICAL = re.compile(r"^\S+ \S+ \d+ CRITICAL ", re.M)
SHA = re.compile(r"^FACTORY_SHA\[([a-z0-9_.-]+)\]=([0-9a-f]{40})$", re.M)
SHA_ANY = re.compile(r"FACTORY_SHA\[([a-z0-9_.-]+)\]")

ODOO_CORE_ADDONS = "/usr/lib/python3/dist-packages/odoo/addons"


def built_shas(log: str) -> dict[str, str] | None:
    """{repository: sha} from the FACTORY_SHA[<repo>]=<sha> lines printed before Odoo starts.
    A repository named more than once anywhere in the log means someone printed one: None."""
    names = SHA_ANY.findall(log)
    if any(names.count(n) != 1 for n in names):
        return None
    return dict(SHA.findall(log)) or None


def started_tests(log: str) -> list[str]:
    return sorted({f"{m}:{t}" for m, t in STARTED.findall(log)})


def parse(log: str, log_path: str | None = None) -> TestReport:
    built = built_shas(log)
    notes = [] if built else ["FACTORY_SHA lines missing or repeated"]
    started = started_tests(log)
    loose, records = SUMMARY_ANY.findall(log), SUMMARY.findall(log)
    if len(loose) != 1 or len(records) != 1:
        notes.append(f"summary lines: {len(loose)} in text, {len(records)} as log records; need 1")
        return TestReport(has_summary=False, built_sha=built, log=log_path, started=started, notes=notes)
    failed, errors, run = (int(x) for x in records[0])
    errors += len(CRITICAL.findall(log))       # a module that fails to load is an error too
    return TestReport(has_summary=True, failed=failed, errors=errors, run=run,
                      built_sha=built, log=log_path, started=started, notes=notes)


def failed_tests(log: str) -> set[str]:
    """{"module:TestClass.test_method"} for every FAIL/ERROR line."""
    return {f"{m}:{t}" for m, t in FAILED.findall(log)}


def odoo_argv(modules: list[str], db: str, addons_path: str, tags: str | None = None) -> list[str]:
    mods = ",".join(modules)
    return ["odoo", "--db_host", "db", "--db_user", "odoo", "--db_password", "odoo", "-d", db,
            "--addons-path", addons_path, "-i", mods, "--with-demo",
            "--test-enable", "--test-tags", tags or ",".join(f"/{m}" for m in modules),
            "--stop-after-init", "--no-http", "--workers", "0", "--max-cron-threads", "0",
            "--log-level", "test",
            "--data-dir", "/tmp/odoo-data"]   # the image default /var/lib/odoo is not writable


ADDONS = "@ADDONS_PATH@"


def addons_dirs(modules, repos: list[str]) -> list[str]:
    """Candidate addons directories: every repository root and the parent of every module."""
    dirs = [f"/work/{r}" for r in repos]
    for m in modules:
        parent = m.path.rsplit("/", 1)[0] if "/" in m.path else ""
        d = f"/work/{m.repo}/{parent}" if parent else f"/work/{m.repo}"
        if d not in dirs:
            dirs.append(d)
    return dirs


def _q(a: str) -> str:
    return "'" + a.replace("'", "'\\''") + "'"


def shell_with_sha(argv: list[str], repos: list[str] | None = None,
                   dirs: list[str] | None = None) -> list[str]:
    """Run argv after printing the sha of every /work/<repo>, so the log itself proves what was built.

    The token @ADDONS_PATH@ becomes core addons + each candidate dir that holds a module
    (Odoo refuses an addons path without one) + every /deps/<repo>.
    """
    repos = repos or ["repo"]
    dirs = dirs or [f"/work/{r}" for r in repos]
    prelude = (f"AP={ODOO_CORE_ADDONS}; "
               f"for d in {' '.join(_q(d) for d in dirs)}; do "
               'ls "$d"/*/__manifest__.py >/dev/null 2>&1 && AP="$AP,$d"; done; '
               'for d in /deps/*/; do [ -d "$d" ] && AP="$AP,${d%/}"; done; ')
    shas = "".join(f'echo "FACTORY_SHA[{r}]=$(git -C /work/{r} rev-parse HEAD)"; ' for r in repos)
    cmd = " ".join('"$AP"' if a == ADDONS else _q(a) for a in argv)
    return ["sh", "-c", f"{prelude}{shas}exec {cmd} 2>&1"]


def test_ids(py_source: str, module: str) -> list[str]:
    """Test ids defined in a holdout file: module:Class.test_method."""
    ids = []
    for node in ast.parse(py_source).body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                    ids.append(f"{module}:{node.name}.{item.name}")
    return ids


AC_TAG = re.compile(r"@ac\b([^\n]*)")
AC_ID = re.compile(r"\bAC-\d+\b")


def test_criteria(py_source: str, module: str) -> dict[str, list[str]]:
    """Test id -> AC ids it checks: `# @ac AC-2, AC-3` on the comment lines right above the test,
    above or between its decorators, or `@ac AC-2` in its docstring. Untagged -> []."""
    lines = py_source.splitlines()
    out: dict[str, list[str]] = {}
    for node in ast.parse(py_source).body:
        if not isinstance(node, ast.ClassDef):
            continue
        for item in node.body:
            if not (isinstance(item, ast.FunctionDef) and item.name.startswith("test")):
                continue
            first = min([item.lineno] + [d.lineno for d in item.decorator_list]) - 1   # 0-based
            above = []
            i = first - 1
            while i >= 0 and lines[i].strip().startswith("#"):
                above.append(lines[i])
                i -= 1
            between = [ln for ln in lines[first:item.lineno - 1] if ln.strip().startswith("#")]
            texts = above + between + [ast.get_docstring(item) or ""]
            acs = [a for t in texts for m in AC_TAG.finditer(t) for a in AC_ID.findall(m.group(1))]
            out[f"{module}:{node.name}.{item.name}"] = sorted(set(acs), key=lambda a: int(a[3:]))
    return out


def holdout_files(holdouts: Path) -> list[tuple[str, Path]]:
    """store/holdouts/<task>/<module>/tests/test_*.py -> [(module, file)]."""
    return [(f.parent.parent.name, f) for f in sorted(holdouts.glob("*/tests/test_*.py"))]
