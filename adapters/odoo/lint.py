"""Lint the changed modules inside the workspace.

Now: ruff syntax and undefined-name checks (E9,F63,F7,F82), every .py compiles, every .xml parses.
Next: OCA pre-commit (pylint-odoo, prettier) once the agent image carries it.
"""
from __future__ import annotations

CHECK_SCRIPT = r"""
import pathlib, py_compile, sys, xml.etree.ElementTree as ET
bad = 0
for mod in sys.argv[1:]:
    for f in pathlib.Path(mod).rglob('*'):
        try:
            if f.suffix == '.py':
                py_compile.compile(str(f), doraise=True)
            elif f.suffix == '.xml':
                ET.parse(f)
        except Exception as exc:
            bad += 1
            print(f'{f}: {exc}')
print(f'FACTORY_LINT_FILES_BAD={bad}')
sys.exit(1 if bad else 0)
"""


def run(ws, h, paths: list[str]) -> tuple[bool, str]:
    """`paths`: module directories inside the workspace (/work/<repo>/<module path>)."""
    out = []
    ok = True
    r = ws.exec(h, ["python3", "-c", CHECK_SCRIPT, *paths], timeout=300)
    out.append(r.stdout + r.stderr)
    ok &= r.exit_code == 0
    r = ws.exec(h, ["ruff", "check", "--no-cache", "--select", "E9,F63,F7,F82", *paths], timeout=300)
    out.append(r.stdout + r.stderr)
    ok &= r.exit_code == 0
    return ok, "\n".join(out)
