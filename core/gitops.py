"""Git operations in the dispatcher's own clone.

The dispatcher never runs git in the agent's tree. The agent's commits arrive as a git bundle
written inside the container; a bundle is plain data, so fetching it does not read any config
or hooks the agent may have planted.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .guards import FileChange, hunk_lines

SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always"]


def git(repo: Path, *args: str, check: bool = True, input: str | None = None) -> str:
    res = subprocess.run(["git", *SAFE, "-C", str(repo), *args], text=True, input=input,
                         capture_output=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {res.stderr.strip()}")
    return res.stdout


def prepare_clone(origin: Path, clone: Path) -> Path:
    """The dispatcher's own clone of `origin`; an existing one is brought up to date first."""
    if (clone / ".git").exists():
        git(clone, "fetch", "-q", "--prune", "origin")
    else:
        clone.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", *SAFE, "clone", "-q", "--no-local", str(origin), str(clone)], check=True,
                       capture_output=True)
        git(clone, "config", "user.name", "odoo-factory")
        git(clone, "config", "user.email", "factory@invalid.localhost")
    return clone


def fetch_bundle(clone: Path, bundle: Path, ref: str) -> str:
    """Fetch HEAD of the bundle into refs/factory/<ref>; return its sha."""
    git(clone, "bundle", "verify", str(bundle))
    git(clone, "fetch", "-q", str(bundle), f"+HEAD:refs/factory/{ref}")
    return git(clone, "rev-parse", f"refs/factory/{ref}").strip()


def is_ancestor(clone: Path, base: str, head: str) -> bool:
    res = subprocess.run(["git", *SAFE, "-C", str(clone), "merge-base", "--is-ancestor", base, head])
    return res.returncode == 0


def changes(clone: Path, base: str, head: str, repo: str = "repo") -> list[FileChange]:
    """Every changed file with its added/removed lines, one file at a time.

    Paths come from `-z` output (NUL-separated, never quoted), so spaces, tabs and non-ASCII
    names cannot hide a file from the guard (review 19.12, B2). A file git counts as binary is
    marked so; the guard decides what to do with it (B3).
    """
    numstat = git(clone, "diff", "--no-renames", "-z", "--numstat", base, head)
    status = git(clone, "diff", "--no-renames", "-z", "--name-status", base, head)
    st: dict[str, str] = {}
    parts = status.split("\0")
    for k in range(0, len(parts) - 1, 2):
        if parts[k]:
            st[parts[k + 1]] = parts[k][0]
    out = []
    for row in numstat.split("\0"):
        if not row:
            continue
        added, removed, path = row.split("\t", 2)
        binary = added == "-" or removed == "-"
        add_l: list[str] = []
        rem_l: list[str] = []
        if not binary:
            add_l, rem_l = hunk_lines(git(clone, "diff", "--no-renames", "-U0", "--no-color",
                                          "--no-ext-diff", base, head, "--", f":(literal){path}"))
        out.append(FileChange(status=st.get(path, "M"), path=path,
                              added=0 if binary else int(added), removed=0 if binary else int(removed),
                              added_lines=add_l, removed_lines=rem_l, repo=repo, binary=binary))
    return out


def show(clone: Path, rev: str, path: str) -> str | None:
    res = subprocess.run(["git", *SAFE, "-C", str(clone), "show", f"{rev}:{path}"], text=True,
                         capture_output=True)
    return res.stdout if res.returncode == 0 else None


def diff_text(clone: Path, base: str, head: str) -> str:
    return git(clone, "diff", "--no-renames", base, head)


def push(clone: Path, remote: Path, sha: str, branch: str) -> None:
    git(clone, "push", "-q", "--force", str(remote), f"{sha}:refs/heads/{branch}")
