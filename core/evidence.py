"""Decide "ready" on facts only, and write the proof pack index.

Never on what a session says about itself.
"""
from __future__ import annotations

import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

BLOCKING = {"critical", "important"}


@dataclass
class TestReport:
    has_summary: bool
    failed: int = 0
    errors: int = 0
    run: int = 0
    built_sha: dict[str, str] | None = None   # repository -> sha the log proves was in the build
    log: str | None = None             # path to the raw log
    started: list[str] = field(default_factory=list)   # "module:Class.test" with a start line
    notes: list[str] = field(default_factory=list)     # why the log was not trusted

    @property
    def passed(self) -> bool:
        return self.has_summary and self.run > 0 and self.failed == 0 and self.errors == 0


def short(shas: dict[str, str]) -> str:
    return ", ".join(f"{n}@{s[:10]}" for n, s in sorted(shas.items()))


@dataclass
class Facts:
    sha: dict[str, str]                         # repository -> pushed sha
    guard_ok: bool = False
    lint_ok: bool = False
    tests: TestReport | None = None
    verdicts: list[dict] = field(default_factory=list)
    holdouts: dict[str, bool] | None = None     # criterion or test id -> passed
    pr: str | None = None
    review_passes: list[str] = field(default_factory=lambda: ["spec", "general"])
    criteria: list[str] = field(default_factory=list)   # AC ids from the spec
    # Mechanical proof per criterion: hidden test id -> AC ids it checks, and the ACs a person
    # declared review-only (with a reason). Enforced when require_ac_coverage is set.
    holdout_criteria: dict[str, list[str]] = field(default_factory=dict)
    review_only: dict[str, str] = field(default_factory=dict)
    require_ac_coverage: bool = False
    # Experiment only (core/experiment.py, checklist 9.3): mechanisms switched off for this run.
    disabled: list[str] = field(default_factory=list)


@dataclass
class Decision:
    ready: bool
    missing: list[str]


def blocking_findings(verdict: dict) -> list[dict]:
    return [f for f in verdict.get("findings", []) if f.get("severity") in BLOCKING]


def criteria_gaps(verdict: dict, acs) -> list[tuple[str, str]]:
    """Criteria from the spec that the spec pass did not mark `met` (missing counts as a gap)."""
    marks = verdict.get("criteria", {})
    return [(ac, marks.get(ac, "not reviewed")) for ac in acs if marks.get(ac) != "met"]


def load_review_only(holdouts: Path | None) -> dict[str, str]:
    """store/holdouts/<id>/criteria.toml: [review_only] AC-5 = "why no hidden test can check it"."""
    f = holdouts / "criteria.toml" if holdouts else None
    if not f or not f.is_file():
        return {}
    with open(f, "rb") as fh:
        return {str(k): str(v) for k, v in tomllib.load(fh).get("review_only", {}).items()}


def ac_coverage(criteria: list[str], holdout_criteria: dict[str, list[str]],
                review_only: dict[str, str]) -> list[str]:
    """Problems that make the hidden tests an incomplete proof of the spec."""
    covered = {a for acs in holdout_criteria.values() for a in acs}
    out = []
    unknown = sorted((covered | set(review_only)) - set(criteria))
    if unknown:
        out.append(f"holdouts name criteria the spec does not have: {', '.join(unknown)}")
    bare = sorted(r for r, reason in review_only.items() if not reason.strip())
    if bare:
        out.append(f"review-only criteria without a reason: {', '.join(bare)}")
    uncovered = [a for a in criteria if a not in covered and a not in review_only]
    if uncovered:
        out.append(f"no hidden test for {', '.join(uncovered)} (tag one with `@ac`, or list it "
                   "under [review_only] in criteria.toml)")
    return out


def ac_results(f: Facts) -> dict[str, dict]:
    """Per criterion: which hidden tests prove it and whether all of them passed."""
    out: dict[str, dict] = {}
    for a in f.criteria:
        tests = sorted(t for t, acs in f.holdout_criteria.items() if a in acs)
        if tests:
            res = f.holdouts or {}
            out[a] = {"holdouts": tests, "passed": all(res.get(t) is True for t in tests)}
        elif a in f.review_only:
            out[a] = {"review_only": f.review_only[a]}
        else:
            out[a] = {"uncovered": True}
    return out


def decide(f: Facts) -> Decision:
    missing: list[str] = []
    if not f.guard_ok:
        missing.append("risk/size guard did not pass")
    if not f.lint_ok:
        missing.append("lint did not pass")
    if f.tests is None:
        missing.append("no module test report")
    else:
        if not f.tests.has_summary:
            missing.append("test report has no summary block")
        elif not f.tests.passed:
            missing.append(f"module tests: {f.tests.failed} failed, {f.tests.errors} errors of {f.tests.run}")
        if f.tests.built_sha != f.sha:
            missing.append("test log does not prove these shas were built")
    # Reviewed means: the dispatcher's workspace for that pass stood at these shas.
    on_sha = [v for v in f.verdicts if v.get("workspace_commits") == f.sha and v.get("commits") == f.sha]
    done = {v.get("reviewer") for v in on_sha}
    absent = [p for p in f.review_passes if p not in done]
    if absent or (len(f.review_passes) < 2 and not any(d.startswith("review") for d in f.disabled)):
        missing.append(f"review passes at {short(f.sha)} missing: {', '.join(absent) or 'need at least 2'}")
    spec_v = next((v for v in on_sha if v.get("reviewer") == "spec"), None)
    if "spec" in f.review_passes and spec_v is not None:
        gaps = criteria_gaps(spec_v, f.criteria)
        if gaps:
            missing.append("criteria not met: " + ", ".join(f"{a}={s}" for a, s in gaps))
    if not f.criteria:
        missing.append("spec has no acceptance criteria")
    for v in on_sha:
        n = len(blocking_findings(v))
        if n:
            missing.append(f"reviewer {v.get('reviewer')}: {n} critical/important finding(s)")
    if "holdouts" in f.disabled:
        pass
    elif not f.holdouts:
        missing.append("no holdout results")
    else:
        failed = sorted(k for k, ok in f.holdouts.items() if not ok)
        if failed:
            missing.append(f"holdouts failed: {', '.join(failed)}")
    if f.require_ac_coverage and "holdouts" not in f.disabled:
        missing += ac_coverage(f.criteria, f.holdout_criteria, f.review_only)
        unproven = [a for a, r in ac_results(f).items() if r.get("passed") is False]
        if unproven:
            missing.append(f"criteria not proven by hidden tests: {', '.join(unproven)}")
    if not f.pr:
        missing.append("no pull request")
    return Decision(ready=not missing, missing=missing)


def write_proof_pack(task_dir: Path, facts: Facts, decision: Decision, extra: dict | None = None) -> Path:
    data = {"facts": asdict(facts), "decision": asdict(decision), **(extra or {})}
    out = task_dir / "evidence.json"
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return out
