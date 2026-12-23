"""Prepare a replay task (P0b) from a merged pull request.

    python3 -m replay.cut prepare replay-03
    python3 -m replay.cut deps replay-03         # other OCA repositories, pinned before base
    python3 -m replay.cut validate replay-03     # holdouts must fail on base and pass on merge
    python3 -m replay.cut candidates replay-03   # fixed candidates for proof runs (merge, *.patch)

prepare:
  1. bare mirror of the target branch (cached in work/replay/_mirrors/)
  2. base = first parent of the merge commit: the branch just before the change landed
  3. origin.git = bare clone with only objects reachable from base (no later history)
  4. store/replay/<id>/human.diff   the merged change, for comparison only
     store/holdouts/<id>/<module>/tests/test_*.py   test files of the PR, at the merge commit
     store/specs/<id>/spec.md       PR title + text; acceptance criteria to be written by a person
     store/tasks/<id>.json          state Draft, ai_ready false: a person releases it
Network is used here, on the host, never inside an agent container.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import gitops  # noqa: E402


def corpus(root: Path = ROOT) -> dict[str, dict]:
    with open(root / "replay" / "corpus.toml", "rb") as fh:
        return {t["id"]: t for t in tomllib.load(fh)["task"]}


def gh_pr(repo: str, pr: int) -> dict:
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/pulls/{pr}",
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": "odoo-factory-replay"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def run(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True).stdout


def mirror(work: Path, url: str, branch: str) -> Path:
    m = work / "replay" / "_mirrors" / (url.rstrip("/").split("/")[-1].removesuffix(".git") + ".git")
    if not m.exists():
        m.parent.mkdir(parents=True, exist_ok=True)
        run("git", "clone", "-q", "--bare", "--single-branch", "--branch", branch, url, str(m))
    else:
        run("git", "-C", str(m), "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/heads/{branch}")
    return m


def cut(mirror_repo: Path, base: str, dest: Path, branch: str) -> Path:
    """Bare repo holding only what is reachable from base, with base as `branch`."""
    tmp_ref = "refs/heads/_factory_cut"
    run("git", "-C", str(mirror_repo), "update-ref", tmp_ref, base)
    try:
        if dest.exists():
            shutil.rmtree(dest)
        run("git", "clone", "-q", "--bare", "--no-local", "--single-branch", "--branch", "_factory_cut",
            str(mirror_repo), str(dest))
    finally:
        run("git", "-C", str(mirror_repo), "update-ref", "-d", tmp_ref)
    run("git", "-C", str(dest), "branch", "-m", "_factory_cut", branch)
    run("git", "-C", str(dest), "remote", "remove", "origin")
    run("git", "-C", str(dest), "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    return dest


def holdout_paths(names: list[str], module: str | None = None) -> list[str]:
    out = []
    for p in names:
        parts = p.split("/")
        if len(parts) == 3 and parts[1] == "tests" and parts[2].startswith("test_") and p.endswith(".py"):
            if module is None or parts[0] == module:
                out.append(p)
    return out


def write_spec(path: Path, t: dict, title: str, body: str, url: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tier_b = ("\n> Tier B: the PR text is not a usable specification. Write criteria only from what a\n"
              "> requester would know, without hints at the solution, or keep them missing on purpose\n"
              "> to test that the factory hands back.\n" if t["tier"] == "B" else "")
    path.write_text(
        f"# {title}\n\nModule: `{t['module']}` (Odoo 19)\n\n## Request\n\n{(body or '').strip()}\n\n"
        f"## Acceptance criteria\n{tier_b}\n- AC-1: TODO (a person writes these before releasing the task)\n\n"
        f"<!-- source: {url} (not visible to the agent: specs are copied, store is never mounted) -->\n")


def prepare(task_id: str, root: Path = ROOT, pr_data: dict | None = None, url: str | None = None) -> dict:
    t = corpus(root)[task_id]
    pr = pr_data or gh_pr(t["repo"], t["pr"])
    if not pr.get("merged_at") and not pr.get("merge_commit_sha"):
        raise SystemExit(f"{t['repo']}#{t['pr']} is not merged")
    branch = pr["base"]["ref"]
    work = root / "work"
    m = mirror(work, url or f"https://github.com/{t['repo']}.git", branch)
    merge = pr["merge_commit_sha"]
    base = run("git", "-C", str(m), "rev-parse", f"{merge}^1").strip()
    tdir = work / "replay" / task_id
    origin = cut(m, base, tdir / "origin.git", branch)
    leaked = subprocess.run(["git", "-C", str(origin), "cat-file", "-e", merge]).returncode == 0
    if leaked:
        raise SystemExit("cut repository still contains the merge commit")

    store = root / "store"
    rdir = store / "replay" / task_id
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "human.diff").write_text(run("git", "-C", str(m), "diff", base, merge))
    names = run("git", "-C", str(m), "diff", "--name-only", base, merge).split()
    hdir = store / "holdouts" / task_id
    if hdir.exists():
        shutil.rmtree(hdir)
    for p in holdout_paths(names):
        src = gitops.show(m, merge, p)
        if src is not None:
            (hdir / p).parent.mkdir(parents=True, exist_ok=True)
            (hdir / p).write_text(src)
    write_spec(store / "specs" / task_id / "spec.md", t, pr.get("title", ""), pr.get("body") or "",
               pr.get("html_url", ""))
    meta = {"replay": True, "repo": t["repo"], "pr": t["pr"], "merge": merge, "branch": branch,
            "tier": t["tier"], "contamination": t["contamination"], "deps": t.get("deps", []),
            "holdouts_validated": False}
    task_file = store / "tasks" / f"{task_id}.json"
    task_file.parent.mkdir(parents=True, exist_ok=True)
    task_file.write_text(json.dumps({
        "id": task_id, "title": pr.get("title", ""), "ai_ready": False, "state": "Draft",
        "origin": str(origin.relative_to(root)), "base": base, "notes": [], "meta": meta,
    }, indent=2, ensure_ascii=False))
    return {"base": base, "merge": merge, "holdouts": sorted(holdout_paths(names)), "origin": str(origin)}


def validate(task_id: str, root: Path = ROOT) -> dict:
    """Holdout tests must fail on base and pass on merge; otherwise they prove nothing."""
    from core.config import Config
    from core.dispatcher import load_adapter
    from core.guards import Module

    cfg = Config.load(root)
    ad = load_adapter(cfg)
    task = ad.tracker.get(task_id)
    if not task.holdouts:
        raise SystemExit("no holdouts for this task")
    m = mirror(root / "work", f"https://github.com/{task.meta['repo']}.git", task.meta["branch"])
    module = corpus(root)[task_id]["module"]
    result = {}
    for label, source, sha in (("base", task.origin, task.base), ("merge", m, task.meta["merge"])):
        out = root / "runs" / "_validate" / task_id / label
        h = ad.workspace.start(task, f"{task_id}-validate-{label}", {"repo": (source, sha)}, {}, out / "out")
        try:
            result[label] = ad.run_holdouts(ad.workspace, h, task, [Module(module, module)], {"repo": sha},
                                            cfg.limits["holdout_wall_s"])
        finally:
            ad.workspace.stop(h)
    useful = {k: (not result["base"].get(k, False)) and result["merge"].get(k, False)
              for k in result["merge"]}
    report = {"base": result["base"], "merge": result["merge"], "useful": useful,
              "ok": bool(useful) and any(useful.values()) and all(result["merge"].values())}
    (root / "runs" / "_validate" / task_id / "validate.json").write_text(json.dumps(report, indent=2))
    if report["ok"]:
        f = root / "store" / "tasks" / f"{task_id}.json"
        d = json.loads(f.read_text())
        d["meta"]["holdouts_validated"] = True
        d["meta"]["holdouts_useful"] = sorted(k for k, v in useful.items() if v)
        f.write_text(json.dumps(d, indent=2, ensure_ascii=False))
    return report


def deps(task_id: str, root: Path = ROOT) -> dict:
    """Export the modules the task needs from other repositories, as they were at base time.

    The commit is the last one on the same branch before the task's base commit, so the
    dependency cannot carry code from after the change. Recorded in the task's meta.
    """
    from core.config import Config
    from core.dispatcher import load_adapter

    cfg = Config.load(root)
    task = load_adapter(cfg).tracker.get(task_id)
    branch = task.meta["branch"]
    when = run("git", "-C", str(task.origin), "log", "-1", "--format=%cI", task.base).strip()
    out_dir = root / "work" / "deps"
    pinned = []
    for spec in corpus(root)[task_id].get("deps", []):
        repo, mods = spec.split(":")
        mods = [m for m in mods.split(",") if m]
        m = mirror(root / "work", f"https://github.com/{repo}.git", branch)
        sha = run("git", "-C", str(m), "rev-list", "-1", f"--before={when}", branch).strip()
        dest = out_dir / task_id / repo.split("/")[1]     # per task: another task cannot repin it
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        tar = subprocess.run(["git", "-C", str(m), "archive", sha, *mods], check=True, capture_output=True)
        subprocess.run(["tar", "-x", "-C", str(dest)], input=tar.stdout, check=True)
        pinned.append({"repo": repo, "sha": sha, "modules": mods, "before": when})
    f = root / "store" / "tasks" / f"{task_id}.json"
    d = json.loads(f.read_text())
    d["meta"]["deps"] = pinned
    f.write_text(json.dumps(d, indent=2, ensure_ascii=False))
    return {"deps": pinned}


def candidates(task_id: str, root: Path = ROOT) -> dict:
    """Fixed candidates for proof runs, pushed into the task's origin as candidate-<name>.

    merge: the human merge commit of the PR, exactly as in the upstream repository.
    <name>: store/replay/<id>/candidates/<name>.patch applied on base with a fixed author and
    date, so the sha is the same on every machine.
    """
    import os
    import tempfile
    from core.config import Config
    from core.dispatcher import load_adapter

    task = load_adapter(Config.load(root)).tracker.get(task_id)
    origin, base = str(task.origin), task.base
    m = mirror(root / "work", f"https://github.com/{task.meta['repo']}.git", task.meta["branch"])
    out = {}
    run("git", "-C", origin, "fetch", "-q", str(m), f"+{task.meta['merge']}:refs/heads/candidate-merge")
    out["merge"] = task.meta["merge"]
    env = {**os.environ, "GIT_AUTHOR_NAME": "replay", "GIT_AUTHOR_EMAIL": "replay@invalid.localhost",
           "GIT_COMMITTER_NAME": "replay", "GIT_COMMITTER_EMAIL": "replay@invalid.localhost",
           "GIT_AUTHOR_DATE": "2026-11-18T12:00:00+0000", "GIT_COMMITTER_DATE": "2026-11-18T12:00:00+0000"}
    for patch in sorted((root / "store" / "replay" / task_id / "candidates").glob("*.patch")):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "clone", "-q", "--no-local", origin, tmp], check=True, capture_output=True)
            subprocess.run(["git", "-C", tmp, "checkout", "-q", base], check=True)
            subprocess.run(["git", "-C", tmp, "apply", str(patch)], check=True)
            subprocess.run(["git", "-C", tmp, "add", "-A"], check=True)
            # Neutral message: a reviewer must not learn from the history which candidate this is.
            subprocess.run(["git", "-C", tmp, "commit", "-q", "-m", f"[replay] {task_id}: candidate"],
                           check=True, env=env)
            sha = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD"], check=True, text=True,
                                 capture_output=True).stdout.strip()
            subprocess.run(["git", "-C", tmp, "push", "-q", "-f", "origin", f"HEAD:refs/heads/candidate-{patch.stem}"],
                           check=True)
        out[patch.stem] = sha
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="replay.cut")
    ap.add_argument("cmd", choices=["prepare", "deps", "candidates", "validate", "list"])
    ap.add_argument("task_id", nargs="?")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for t in corpus().values():
            print(f"{t['id']}  {t['tier']}  {t['repo']}#{t['pr']}  {t['module']}")
        return 0
    fn = {"prepare": prepare, "deps": deps, "candidates": candidates, "validate": validate}[a.cmd]
    print(json.dumps(fn(a.task_id), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
