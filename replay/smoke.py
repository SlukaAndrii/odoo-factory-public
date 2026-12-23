"""Build the smoke origin: a tiny Odoo module with a base commit and two fixed candidates.

    python3 -m replay.smoke            # work/smoke/origin.git, prints the shas
    python3 -m replay.smoke --check    # also fail if the shas differ from store/tasks/smoke-*.json

Dates, author and content are fixed, so the shas are the same on every machine and the task
files can name them. Tasks that use this origin:
  smoke-01  the agent implements the spec (needs a Claude session)
  smoke-02  fixed candidate with a known defect: `split(" ")`; its own tests pass, the hidden
            tests must reject it (verdict REJECTED)
  smoke-03  fixed candidate, the correct version: every check passes (ready)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MANIFEST = '''{
    "name": "Smoke Note",
    "version": "19.0.1.0.0",
    "license": "LGPL-3",
    "depends": ["base"],
    "data": ["security/ir.model.access.csv"],
    "installable": True,
}
'''
ACCESS = '''id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink
access_smoke_note_user,smoke.note user,model_smoke_note,base.group_user,1,1,1,1
'''
MODEL_BASE = '''from odoo import fields, models


class SmokeNote(models.Model):
    _name = "smoke.note"
    _description = "Smoke note"

    name = fields.Char(required=True)
    body = fields.Text()
'''
MODEL_CANDIDATE = '''from odoo import api, fields, models


class SmokeNote(models.Model):
    _name = "smoke.note"
    _description = "Smoke note"

    name = fields.Char(required=True)
    body = fields.Text()
    word_count = fields.Integer(string="Word Count", compute="_compute_word_count", store=True)

    @api.depends("body")
    def _compute_word_count(self):
        for note in self:
            note.word_count = {expr}
'''
BAD = 'len(note.body.split(" ")) if note.body else 0'   # breaks on blanks, tabs, newlines
GOOD = "len(note.body.split()) if note.body else 0"
# The candidates' own tests: single spaces only, so the defect passes them.
OWN_TESTS = '''from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWordCount(TransactionCase):
    def test_field(self):
        field = self.env["smoke.note"]._fields["word_count"]
        self.assertEqual((field.type, field.store, field.string), ("integer", True, "Word Count"))

    def test_count(self):
        self.assertEqual(self.env["smoke.note"].create({"name": "n", "body": "a b c"}).word_count, 3)

    def test_empty(self):
        self.assertEqual(self.env["smoke.note"].create({"name": "n"}).word_count, 0)

    def test_write(self):
        note = self.env["smoke.note"].create({"name": "n", "body": "a b"})
        note.write({"body": "a b c"})
        self.assertEqual(note.word_count, 3)
'''


def _git(cwd: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "smoke", "GIT_AUTHOR_EMAIL": "smoke@invalid.localhost",
           "GIT_COMMITTER_NAME": "smoke", "GIT_COMMITTER_EMAIL": "smoke@invalid.localhost",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    if date:
        env |= {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, text=True,
                          capture_output=True).stdout.strip()


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def build(work: Path) -> dict[str, str]:
    out = work / "smoke"
    if out.exists():
        shutil.rmtree(out)
    src = out / "src"
    src.mkdir(parents=True)
    _git(src, "init", "-q", "-b", "main")
    m = "smoke_note/"
    _write(src, {m + "__manifest__.py": MANIFEST, m + "__init__.py": "from . import models\n",
                 m + "models/__init__.py": "from . import smoke_note\n",
                 m + "models/smoke_note.py": MODEL_BASE, m + "security/ir.model.access.csv": ACCESS})
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "[ADD] smoke_note: notes", date="2026-12-15T12:00:00+0000")
    shas = {"base": _git(src, "rev-parse", "HEAD")}
    for name, expr, date in [("bad", BAD, "2026-12-15T12:10:00+0000"),
                             ("good", GOOD, "2026-12-15T12:20:00+0000")]:
        _git(src, "checkout", "-q", "-B", f"candidate-{name}", shas["base"])
        _write(src, {m + "models/smoke_note.py": MODEL_CANDIDATE.format(expr=expr),
                     m + "tests/__init__.py": "from . import test_word_count\n",
                     m + "tests/test_word_count.py": OWN_TESTS})
        _git(src, "add", "-A")
        _git(src, "commit", "-q", "-m", "[IMP] smoke_note: word count of the body", date=date)
        shas[name] = _git(src, "rev-parse", "HEAD")
    _git(out, "clone", "-q", "--bare", "--no-local", str(src), "origin.git")
    _git(out / "origin.git", "fetch", "-q", str(src), "+refs/heads/*:refs/heads/*")
    return shas


def check(shas: dict[str, str], store: Path) -> list[str]:
    want = {"smoke-01": ("base", None), "smoke-02": ("base", "bad"), "smoke-03": ("base", "good")}
    bad = []
    for tid, (base, cand) in want.items():
        d = json.loads((store / "tasks" / f"{tid}.json").read_text())
        if d["base"] != shas[base]:
            bad.append(f"{tid}: base {d['base'][:12]} != {shas[base][:12]}")
        got = (d.get("meta", {}).get("candidate") or {}).get("repo")
        if cand and got != shas[cand]:
            bad.append(f"{tid}: candidate {str(got)[:12]} != {shas[cand][:12]}")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="replay.smoke")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    shas = build(ROOT / "work")
    print(json.dumps(shas, indent=2))
    if a.check:
        bad = check(shas, ROOT / "store")
        for b in bad:
            print(b, file=sys.stderr)
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
