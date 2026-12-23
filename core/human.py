"""Steps only a person takes: approve a spec, lift a guard rule, decide on a ready task.

`--by` is a signature, not authentication, so an agent with a shell could sign for the person.
These commands refuse to run from an agent session (its environment marks it) or without a
terminal, and ask the person to type the task id after reading what they sign. A speed bump, not
a proof: an agent that strips its environment and fakes a terminal gets through, and so does
anyone with the person's account. The guard against that is the person's own terminal.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping

# Variables an agent session sets in the shells it starts (Claude Code, the Agent SDK, Codex).
AGENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "AI_AGENT",
             "CODEX_SANDBOX", "CODEX_SESSION_ID")


def refusal(environ: Mapping[str, str], interactive: bool) -> str | None:
    marks = [v for v in AGENT_ENV if environ.get(v)]
    if marks:
        return (f"refused: an agent session runs this shell ({', '.join(marks)}); "
                "a person runs this command in their own terminal")
    if not interactive:
        return "refused: no terminal; a person runs this command in their own terminal"
    return None


def confirm(task_id: str, what: str, environ: Mapping[str, str] | None = None,
            interactive: bool | None = None, ask: Callable[[str], str] = input) -> str | None:
    """None when a person confirmed; otherwise why not."""
    environ = os.environ if environ is None else environ
    interactive = sys.stdin.isatty() and sys.stdout.isatty() if interactive is None else interactive
    why = refusal(environ, interactive)
    if why:
        return why
    print(what)
    if ask(f"Type the task id ({task_id}) to sign: ").strip() != task_id:
        return "not confirmed"
    return None
