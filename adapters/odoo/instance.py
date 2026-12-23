"""Docker workspace: one compose project per stage run.

Services: db (postgres, tmpfs), proxy (allow-list egress), agent (Odoo image + git + Claude Code).
Only the proxy has a route out; db and agent sit on an internal network.
Mounts in the agent: /src/<repo>.git (ro) per repository, /task (ro), /out (rw), /work (rw scratch),
/deps (ro, other addon repositories), /home/agent/.claude (per-run copy of the sign-in).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from core.interfaces import ExecResult, Task

HERE = Path(__file__).parent

SETUP = r"""set -e
# Self-test byproducts never reach a commit (live run 15.12: the agent committed __pycache__).
printf '__pycache__/\n*.py[co]\n' > /tmp/factory.gitignore
for spec in $REPOS; do
  n="${spec%%=*}"; REF="${spec#*=}"
  # --no-local: only objects reachable from the refs, never leftovers of an earlier run (B12)
  git clone -q --no-local "/src/$n.git" "/work/$n"
  cd "/work/$n"
  if git rev-parse -q --verify "origin/$REF^{commit}" >/dev/null; then T="origin/$REF"; else T="$REF"; fi
  git checkout -q -B work "$T"
  # No branch names from the dispatcher's repository (they carry task ids such as "...-bad").
  git remote remove origin
  git config user.name odoo-factory-agent
  git config user.email agent@invalid.localhost
  git config core.excludesFile /tmp/factory.gitignore
  cd /work
done
for i in $(seq 1 60); do pg_isready -h db -U odoo -q && exit 0; sleep 1; done
echo "database did not come up" >&2; exit 1
"""


@dataclass
class DockerHandle:
    project: str
    compose: Path
    out_dir: Path
    run_dir: Path
    log: list[str] = field(default_factory=list)


class DockerWorkspace:
    def __init__(self, cfg, deps_dir: Path | None = None):
        d = cfg.docker
        self.docker = list(d.get("command", ["docker"]))
        self.agent_image = d["agent_image"]
        self.db_image = d["db_image"]
        self.proxy_image = d["proxy_image"]
        self.credentials = Path(os.path.expanduser(d["claude_credentials"]))
        # The container may only reach the model API, so the access token is refreshed on the
        # host before each copy; `claude auth status` refreshes an expired one (checked 15.12).
        self.refresh = list(d.get("claude_refresh", ["claude", "auth", "status"]))
        self.work = cfg.path("work")
        self.deps_dir = deps_dir

    # compose file ---------------------------------------------------------------------------
    def compose_spec(self, run_dir: Path, sources: dict[str, tuple[Path, str]],
                     mounts: dict[str, Path], out_dir: Path, session: bool = False,
                     deps: Path | None = None) -> dict:
        """`session`: a Claude session runs here and needs the sign-in and the model API. Every
        other stage (tests, holdouts, baseline) runs agent-written code, so it gets neither: no
        credentials and no route out (review 19.12, B7)."""
        vols = [f"{src}:/src/{name}.git:ro" for name, (src, _ref) in sorted(sources.items())]
        vols += [f"{out_dir}:/out", f"{run_dir / 'work'}:/work"]
        if session:
            vols.append(f"{run_dir / 'claude'}:/home/agent/.claude")
        vols += [f"{host}:{target}:ro" for target, host in mounts.items()]
        if deps and deps.exists():
            vols.append(f"{deps}:/deps:ro")
        uid = f"{os.getuid()}:{os.getgid()}"
        return {
            "services": {
                "db": {
                    "image": self.db_image,
                    "environment": {"POSTGRES_USER": "odoo", "POSTGRES_PASSWORD": "odoo",
                                    "POSTGRES_DB": "postgres"},
                    "tmpfs": ["/var/lib/postgresql/data"],
                    "networks": ["internal"],
                },
                **({"proxy": {
                    "image": self.proxy_image,
                    "volumes": [f"{HERE / 'image' / 'squid.conf'}:/etc/squid/squid.conf:ro"],
                    "networks": ["internal", "egress"],
                }} if session else {}),
                "agent": {
                    "image": self.agent_image,
                    "user": uid,
                    "command": ["sleep", "infinity"],
                    "working_dir": "/work",
                    "environment": {
                        "HOME": "/home/agent",
                        **({"HTTPS_PROXY": "http://proxy:3128", "HTTP_PROXY": "http://proxy:3128",
                            "NO_PROXY": "db,localhost,127.0.0.1"} if session else {}),
                        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                        "DISABLE_AUTOUPDATER": "1",
                        "PYTHONDONTWRITEBYTECODE": "1",
                        "PGHOST": "db", "PGUSER": "odoo", "PGPASSWORD": "odoo",
                    },
                    "volumes": vols,
                    "depends_on": ["db", "proxy"] if session else ["db"],
                    "networks": ["internal"],
                    "mem_limit": "4g",
                    "pids_limit": 1024,
                },
            },
            "networks": {"internal": {"internal": True}, **({"egress": {}} if session else {})},
        }

    def _compose(self, h: DockerHandle, *args: str, **kw) -> subprocess.CompletedProcess:
        return subprocess.run([*self.docker, "compose", "-p", h.project, "-f", str(h.compose), *args],
                              text=True, capture_output=True, **kw)

    # Workspace protocol ---------------------------------------------------------------------
    def start(self, task: Task, run_id: str, sources: dict[str, tuple[Path, str]],
              mounts: dict[str, Path], out_dir: Path, session: bool = False) -> DockerHandle:
        run_dir = self.work / task.id / "ws" / run_id
        if run_dir.exists():
            shutil.rmtree(run_dir)
        (run_dir / "work").mkdir(parents=True)
        (run_dir / "claude").mkdir()
        out_dir.mkdir(parents=True, exist_ok=True)
        if session and self.credentials.exists():
            self._refresh_credentials()
            shutil.copy(self.credentials, run_dir / "claude" / ".credentials.json")
        # Dependencies pinned for this task (cut.py deps writes work/deps/<task>/), else shared.
        deps = None
        if self.deps_dir:
            deps = self.deps_dir / task.id if (self.deps_dir / task.id).is_dir() else self.deps_dir
        compose = run_dir / "compose.json"
        compose.write_text(json.dumps(self.compose_spec(run_dir, sources, mounts, out_dir, session, deps),
                                      indent=2))
        # The full run id is hashed in: a cut-off name could collide with another run (B10).
        slug = "".join(c if c.isalnum() else "-" for c in run_id.lower())[:40]
        project = f"f-{slug}-{hashlib.sha256(run_id.encode()).hexdigest()[:8]}"
        h = DockerHandle(project=project, compose=compose, out_dir=out_dir, run_dir=run_dir)
        up = self._compose(h, "up", "-d", "--quiet-pull")
        if up.returncode != 0:
            self.stop(h)
            raise RuntimeError(f"compose up failed: {up.stderr[-2000:]}")
        repos = " ".join(f"{n}={ref}" for n, (_src, ref) in sorted(sources.items()))
        setup = self.exec(h, ["sh", "-c", SETUP], timeout=600, env={"REPOS": repos})
        if setup.exit_code != 0:
            self.stop(h)
            raise RuntimeError(f"workspace setup failed: {setup.stderr[-2000:]}")
        return h

    def _refresh_credentials(self) -> None:
        if not self.refresh:
            return
        try:
            subprocess.run(self.refresh, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            pass    # an expired token then fails the session with a clear 401 in the proof pack

    def exec(self, h: DockerHandle, argv: list[str], stdin: str | None = None,
             timeout: float | None = None, env: dict[str, str] | None = None) -> ExecResult:
        env_args = [a for k, v in (env or {}).items() for a in ("-e", f"{k}={v}")]
        cmd = [*self.docker, "compose", "-p", h.project, "-f", str(h.compose), "exec", "-T",
               *env_args, "agent", *argv]
        t0 = time.monotonic()
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             start_new_session=True)
        try:
            out, err = p.communicate(stdin, timeout=timeout)
            return ExecResult(p.returncode, out, err, False, time.monotonic() - t0)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            out, err = p.communicate()
            # The client is gone; the process inside dies with the project in stop().
            return ExecResult(-9, out or "", err or "", True, time.monotonic() - t0)

    def stop(self, h: DockerHandle) -> None:
        logs = self._compose(h, "logs", "--no-color")
        (h.run_dir / "compose.log").write_text(logs.stdout + logs.stderr)
        self._compose(h, "down", "-v", "--remove-orphans", "-t", "5")
        cred = h.run_dir / "claude" / ".credentials.json"
        if cred.exists():
            cred.unlink()
