"""Policy exceptions: a person lifts one guard rule for named paths of one task, for a while.

Task file (store/tasks/<id>.json):
    "exceptions": [{"rule": "sudo_or_sql", "repo": "repo",
                    "paths": ["my_module/models/stock_move.py"],
                    "reason": "purchase users cancel the moves; landed costs need the superuser",
                    "approved_by": "A Person", "expires": "2026-12-31"}]

An exception is checked before claim (rule exists and may be lifted, every field is filled, not
expired), shown to the agent and the reviewers in the stage header, applied by the guard only to
its paths, and recorded in the proof pack. Some rules are never lifted.
"""
from __future__ import annotations

import datetime as _dt
from fnmatch import fnmatch

# Rules that guard the evidence itself: no task may lift them.
NEVER = {"test_tampering", "test_report_markers", "private_terms", "test_skipped", "test_removed"}
FIELDS = ("rule", "paths", "reason", "approved_by", "expires")


def problems(exceptions: list[dict], rule_ids: set[str], today: _dt.date | None = None) -> list[str]:
    today = today or _dt.date.today()
    out = []
    for i, e in enumerate(exceptions, 1):
        missing = [f for f in FIELDS if not e.get(f)]
        if missing:
            out.append(f"exception {i}: missing {', '.join(missing)}")
            continue
        if e["rule"] in NEVER:
            out.append(f"exception {i}: rule {e['rule']} can never be lifted")
        elif e["rule"] not in rule_ids:
            out.append(f"exception {i}: no guard rule {e['rule']}")
        if not isinstance(e["paths"], list) or not all(isinstance(p, str) and p.strip() for p in e["paths"]):
            out.append(f"exception {i}: paths must be a list of file paths or patterns")
        elif any(p.strip().startswith("*") or "**" in p for p in e["paths"]):
            out.append(f"exception {i}: a path must start with a directory, not a wildcard "
                       "(`*.py` would lift the rule for the whole repository)")
        try:
            if _dt.date.fromisoformat(str(e["expires"])) < today:
                out.append(f"exception {i}: expired on {e['expires']}")
        except ValueError:
            out.append(f"exception {i}: expires must be a date (YYYY-MM-DD)")
        if str(e["approved_by"]).strip().lower() in ("agent", "factory", "odoo-factory"):
            out.append(f"exception {i}: must be approved by a person")
    return out


def waiver(exceptions: list[dict], rule_id: str, repo: str, path: str) -> dict | None:
    """The exception that lifts `rule_id` for this file, if any."""
    if rule_id in NEVER:
        return None
    for e in exceptions:
        if e.get("rule") == rule_id and e.get("repo", "repo") == repo and \
                any(fnmatch(path, p) for p in e.get("paths", [])):
            return e
    return None


def header(exceptions: list[dict]) -> str:
    """Stage header lines: what the agent may do, and what the reviewers must look at."""
    if not exceptions:
        return ""
    lines = ["Approved policy exceptions for this task (a person approved each one; outside these "
             "paths the rule still applies):"]
    for e in exceptions:
        lines.append(f"- rule `{e['rule']}` is lifted in {', '.join(e['paths'])} "
                     f"(repository {e.get('repo', 'repo')}), until {e['expires']}, approved by "
                     f"{e['approved_by']}. Reason: {e['reason']} Use it only for that reason; "
                     "reviewers check that.")
    return "\n".join(lines) + "\n"
