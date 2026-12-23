"""Stage definitions and session prompts. The stage procedure lives in stages/<name>.md."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .interfaces import Task


@dataclass(frozen=True)
class Stage:
    name: str
    command_file: str | None     # None: no LLM session, dispatcher/adapter only
    limit_key: str
    tools: str | None = None     # None: the default tool set; else the only built-in tools


IMPLEMENT = Stage("implement", "implement.md", "implement_wall_s")
TRIAGE = Stage("triage", "triage.md", "triage_wall_s")
# The reviewer never runs anything: code it ran would be the author's code, in a container where
# it could tamper with the review. Not configurable on purpose.
REVIEW = Stage("review", "review.md", "review_wall_s", tools="Read,Grep,Glob")
TEST = Stage("test", None, "test_wall_s")
HOLDOUT = Stage("holdout", None, "holdout_wall_s")

VERDICT_SEVERITIES = {"critical", "important", "minor"}
CRITERION_STATES = {"met", "not_met", "unclear"}

VERDICT_SCHEMA = {
    "type": "object",
    "required": ["commits", "findings", "criteria"],
    "properties": {
        "commits": {"type": "object", "additionalProperties": {"type": "string"}},
        "findings": {"type": "array", "items": {
            "type": "object", "required": ["severity", "summary"],
            "properties": {"severity": {"enum": sorted(VERDICT_SEVERITIES)},
                           "file": {"type": "string"}, "line": {"type": "integer"},
                           "criterion": {"type": "string"}, "summary": {"type": "string"},
                           "verified": {"type": "boolean"}}}},
        "criteria": {"type": "object", "additionalProperties": {"enum": sorted(CRITERION_STATES)}},
    },
}


def verdict_from_session(result: dict | None) -> str | None:
    """The verdict is the session's final answer on stdout, never a file in /out.

    Code of the change can run in a workspace and write files there; it cannot write the answer
    the dispatcher reads from the `claude -p` process. Structured output first, else the result
    text (a bare JSON object, optionally in a ```json fence).
    """
    if not result:
        return None
    so = result.get("structured_output")
    if isinstance(so, dict):
        return json.dumps(so)
    text = (result.get("result") or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    text = text.strip()
    return text if text.startswith("{") else None


def prompt(root: Path, stage: Stage, task: Task, extra: str = "",
           appendix: str | None = None) -> str:
    """Stage prompt: header the dispatcher writes, then stages/<file>.md (+ a checklist)."""
    body = (root / "stages" / stage.command_file).read_text()
    if appendix:
        body = f"{body}\n\n{appendix}"
    # The task id and title are the tracker's words and may say what a candidate is for ("known
    # defect"); a session sees only the spec's own heading (review 19.12).
    header = (
        f"Factory stage: {stage.name}\n"
        f"Task: {spec_title(task)}\n"
        f"Specification: /task/spec.md\n"
        + "".join(f"Repository: /work/{r.name} (base commit {r.base})\n" for r in task.repos) +
        f"Write every output file to /out/.\n"
    )
    return f"{header}{extra}\n---\n\n{body}"


def spec_title(task: Task) -> str:
    for line in task.spec.read_text().splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return "see /task/spec.md"


def review_checklist(root: Path, pass_name: str) -> str:
    """stages/review-<pass>.md: what this narrow review pass looks at. A missing file is an error."""
    return (root / "stages" / f"review-{pass_name}.md").read_text()


def validate_verdict(raw: str, reviewer: str, repos: list[str] | None = None
                     ) -> tuple[dict | None, str | None]:
    """Parse /out/verdict.json. Malformed output is a stage failure, not a pass.

    `commits` names the reviewed sha of every repository; with one repository a plain `commit`
    is accepted and normalised to `commits`.
    """
    repos = repos or ["repo"]
    try:
        v = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"verdict.json is not JSON: {exc}"
    if not isinstance(v, dict):
        return None, "verdict.json is not an object"
    if "commits" not in v and isinstance(v.get("commit"), str) and len(repos) == 1:
        v["commits"] = {repos[0]: v["commit"]}
    commits = v.get("commits")
    if not isinstance(commits, dict) or not all(isinstance(s, str) for s in commits.values()):
        return None, "verdict.json has no commits"
    if sorted(commits) != sorted(repos):
        return None, f"verdict.json commits name {sorted(commits)}, expected {sorted(repos)}"
    findings = v.get("findings")
    if not isinstance(findings, list):
        return None, "verdict.json has no findings list"
    for f in findings:
        if not isinstance(f, dict) or f.get("severity") not in VERDICT_SEVERITIES:
            return None, f"bad finding: {f!r}"
    criteria = v.get("criteria", {})
    if not isinstance(criteria, dict) or any(s not in CRITERION_STATES for s in criteria.values()):
        return None, "bad criteria map"
    v["reviewer"] = reviewer          # the dispatcher names the reviewer, not the session
    return v, None
