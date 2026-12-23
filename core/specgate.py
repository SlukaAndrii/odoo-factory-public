"""Spec readiness: a deterministic check before a task may start. No LLM.

A task without testable acceptance criteria is not work for the factory: it goes back to a person
before a single token is spent.
"""
from __future__ import annotations

import re

AC_LINE = re.compile(r"^\s*(?:[-*]\s*)?\**(AC-\d+)\**\s*[:.)\]-]\s*(.*)$", re.M)
PLACEHOLDER = re.compile(r"\b(TODO|TBD|FIXME|XXX)\b|\?\?\?")
MIN_AC_WORDS = 3


def criteria(text: str) -> dict[str, str]:
    """AC id -> criterion text, in order of appearance."""
    return {m.group(1): m.group(2).strip() for m in AC_LINE.finditer(_strip_comments(text))}


def problems(text: str) -> list[str]:
    body = _strip_comments(text)
    out: list[str] = []
    acs = criteria(text)
    if not acs:
        out.append("no acceptance criteria (lines like `- AC-1: ...`)")
    ids = [m.group(1) for m in AC_LINE.finditer(body)]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        out.append(f"duplicate criteria ids: {', '.join(dup)}")
    for ac, txt in acs.items():
        if len(txt.split()) < MIN_AC_WORDS:
            out.append(f"{ac} is too short to test: {txt!r}")
    hits = sorted({m.group(0) for m in PLACEHOLDER.finditer(body)})
    if hits:
        out.append(f"placeholders left in the spec: {', '.join(hits)}")
    return out


def _strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)
