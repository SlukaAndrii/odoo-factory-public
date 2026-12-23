"""Copy the proof of finished runs into the repository, so a reader can check it without the run.

    python3 -m core.export runs docs/proof

`runs/` stays out of git: it holds bundles, credentials copies for a moment, and session
transcripts. This keeps what a reader needs to check a verdict: the decision and its facts, the
diff, the guard, the test and hidden-test reports with their logs, every review verdict and the
prompt it was given, the cost of each stage, and the agent's changelog. Absolute paths of this
machine become relative; nothing else is changed, so every SHA and number stays as it was.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from fnmatch import fnmatch
from pathlib import Path

KEEP = [
    "state.json", "claim.json", "evidence.json", "rejected.json", "outcome.json", "events.jsonl",
    "spec.approved.md", "experiment.json", "report.json", "validate.json",
    "r*/diff.patch", "r*/guard/guard.json", "r*/test/report.json", "r*/test/tests.log",
    "r*/test/lint.log", "r*/holdout/holdouts.json", "r*/holdout/holdouts.log",
    "r*/review-*/verdict.json", "r*/review-*/prompt.md", "r*/*/cost.json",
    "r*/implement/prompt.md", "r*/implement/out/changelog.md", "r*/implement/out/release_note.md",
    "r*/implement/out/handback.md", "r*/candidate/candidate.json",
]
SKIP_DIRS = {"archive"}


def task_dirs(runs: Path):
    """Every directory that holds one run of one task (also experiments, flaky, validate)."""
    for state in sorted(runs.rglob("*.json")):
        if state.name in ("state.json", "report.json", "validate.json") and \
                not SKIP_DIRS & set(state.relative_to(runs).parts):
            d = state.parent
            if state.name == "report.json" and d.parent.name in ("test",):
                continue
            yield d


def scrub(text: str, roots: list[str]) -> str:
    for root, repl in roots:
        text = text.replace(root, repl)
    return text


def export(runs: Path, out: Path) -> list[Path]:
    project = str(runs.resolve().parent)
    roots = [(project + "/", ""), (project, "."), (str(Path.home()), "~")]
    written = []
    seen = set()
    for d in task_dirs(runs):
        if d in seen:
            continue
        seen.add(d)
        for f in sorted(p for p in d.rglob("*") if p.is_file()):
            rel = f.relative_to(d)
            if SKIP_DIRS & set(rel.parts) or not any(fnmatch(str(rel), k) for k in KEEP):
                continue
            target = out / f.relative_to(runs)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(scrub(f.read_text(encoding="utf-8", errors="replace"), roots),
                              encoding="utf-8")
            written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="export")
    ap.add_argument("runs")
    ap.add_argument("out")
    a = ap.parse_args(argv)
    out = Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    files = export(Path(a.runs), out)
    print(f"{len(files)} files in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
