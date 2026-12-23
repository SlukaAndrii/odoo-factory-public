"""Run one headless Claude Code session inside a workspace and record what happened."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import cost, outfiles
from .interfaces import Handle, Workspace
from .runs import write_json


@dataclass
class Session:
    exit_code: int
    timed_out: bool
    result: dict | None
    handback: str | None


def claude_argv(agent_cfg: dict, tools: str | None = None, json_schema: dict | None = None,
                max_budget_usd: float | None = None) -> list[str]:
    """`tools`: the only built-in tools the session gets ("Read,Grep,Glob" for review: nothing
    that runs code). `json_schema`: the final answer is structured output, read from stdout."""
    argv = ["claude", "-p", "--output-format", "json",
            "--max-turns", str(agent_cfg.get("max_turns", 200))]
    if agent_cfg.get("model"):
        argv += ["--model", agent_cfg["model"]]
    if tools is not None:
        argv += ["--tools", tools]
    if json_schema is not None:
        argv += ["--json-schema", json.dumps(json_schema, separators=(",", ":"))]
    if max_budget_usd is not None:
        argv += ["--max-budget-usd", f"{max_budget_usd:.2f}"]
    return argv + list(agent_cfg.get("extra_args", []))


def run(ws: Workspace, h: Handle, prompt: str, agent_cfg: dict, timeout: float,
        stage: str, out: Path, tools: str | None = None, json_schema: dict | None = None,
        max_budget_usd: float | None = None) -> Session:
    (out / "prompt.md").write_text(prompt)
    res = ws.exec(h, claude_argv(agent_cfg, tools, json_schema, max_budget_usd), stdin=prompt,
                  timeout=timeout)
    (out / "session.stdout").write_text(res.stdout)
    (out / "session.stderr").write_text(res.stderr)
    try:
        result = json.loads(res.stdout) if res.stdout.strip() else None
    except json.JSONDecodeError:
        result = None
    write_json(out / "cost.json", cost.record(result, stage, res.wall_s, res.timed_out, res.exit_code))
    try:
        text = outfiles.read_text(h.out_dir / "handback.md")
        handback = text.strip()[:4000] if text is not None else None
    except outfiles.UnsafeFile as exc:   # a symlink to a host file must never be read or quoted
        handback = f"(handback refused: {exc})"
    return Session(exit_code=res.exit_code, timed_out=res.timed_out, result=result, handback=handback)
