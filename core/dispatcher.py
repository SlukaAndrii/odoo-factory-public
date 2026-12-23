"""Dispatcher: a plain polling service, no LLM.

spec gate -> claim -> implement -> risk/size -> lint + module tests -> holdouts -> review passes -> ready
Every decision is taken on facts: commits, guard result, test report, verdict files, exit codes.
The dispatcher is the only writer to the tracker and the only pusher.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import agent, cost, evidence, gitops, guards, human, killswitch, outfiles, policy, specgate, stages
from .config import Config
from .interfaces import Adapter, Task
from .runs import log_event, now, set_state, stage_dir, write_json


class HandBack(Exception):
    pass


class Stopped(Exception):
    pass


class OverBudget(Exception):
    pass


EXPERIMENT_SWITCHES = {"holdouts", "reviews", "review:spec", "review:security", "review:architecture"}


class Dispatcher:
    def __init__(self, cfg: Config, adapter: Adapter, disabled: frozenset[str] = frozenset(),
                 runs_dir: Path | None = None, work_dir: Path | None = None, run_prefix: str = ""):
        """`disabled` and `runs_dir` exist for core/experiment.py only (checklist 9.3): switch a
        mechanism off and keep the result apart from the real proof packs."""
        unknown = set(disabled) - EXPERIMENT_SWITCHES
        if unknown:
            raise ValueError(f"unknown experiment switches: {sorted(unknown)}")
        if disabled and runs_dir is None:
            raise ValueError("an experiment must write its runs apart from runs/")
        self.disabled = frozenset(disabled)
        self.cfg = cfg
        self.ad = adapter
        self.ws = adapter.workspace
        self.tracker = adapter.tracker
        self.runs = runs_dir or cfg.path("runs")
        # An experiment gets its own clones, pushed branches and container names (review, B10).
        self.work = work_dir or cfg.path("work")
        self.run_prefix = run_prefix
        self.rules = guards.load_rules(adapter.rules_path)
        self.rules["private"] = guards.private_rule()   # host list, never in this repository

    # -- helpers -----------------------------------------------------------------------------
    def _gate(self, task: Task, new_start: bool = False) -> None:
        reason = killswitch.stop_reason(self.cfg.path("stop_flag"), self.tracker, self.runs,
                                        self.cfg.limits["daily_starts"], new_start)
        if reason:
            log_event(self.runs, task.id, "stopped", reason=reason)
            raise Stopped(reason)

    def _budget(self, task: Task) -> float | None:
        """Dollar cap per task over all rounds and stages. Checked before every session starts;
        returns what is left, which also caps the session itself (--max-budget-usd)."""
        cap = self.cfg.limits.get("task_budget_usd")
        if not cap:
            return None
        spent, _ = cost.task_cost(self.runs / task.id)
        if spent >= cap:
            log_event(self.runs, task.id, "over_budget", spent=round(spent, 4), cap=cap)
            raise OverBudget(f"budget spent: ${spent:.2f} of ${cap:.2f}")
        return cap - spent

    def _task_input(self, d: Path, task: Task, files: dict[str, str]) -> Path:
        """Per-run /task directory: a copy of the spec plus what this stage may see."""
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy(task.spec, d / "spec.md")
        for name, text in files.items():
            (d / name).write_text(text)
        return d

    def _session_stage(self, task: Task, rnd: int, stage: stages.Stage,
                       sources: dict[str, tuple[Path, str]], files: dict[str, str],
                       run_name: str | None = None, extra: str = "", appendix: str | None = None):
        """One LLM session in a fresh workspace.

        Returns (session, {repo: bundle}, out_dir, {repo: sha the workspace started at}). The start
        shas are read by the dispatcher before the session runs, so no agent code has run yet.
        """
        self._gate(task)
        remaining = self._budget(task)
        name = run_name or stage.name
        sd = stage_dir(self.runs, task.id, rnd, name)
        tdir = self._task_input(self.work / task.id / f"r{rnd}-{name}-task", task, files)
        h = self.ws.start(task, f"{self.run_prefix}{task.id}-r{rnd}-{name}", sources, {"/task": tdir},
                          sd / "out", session=True)
        try:
            started_at = {}
            for r in task.repos:
                at = self.ws.exec(h, ["git", "-C", f"/work/{r.name}", "rev-parse", "HEAD"])
                started_at[r.name] = at.stdout.strip() if at.exit_code == 0 else ""
            prompt = stages.prompt(self.cfg.root, stage, task, policy.header(task.exceptions) + extra,
                                   appendix)
            schema = stages.VERDICT_SCHEMA if stage is stages.REVIEW else None
            sess = agent.run(self.ws, h, prompt, self.cfg.agent, self.cfg.limits[stage.limit_key],
                             name, sd, tools=stage.tools, json_schema=schema,
                             max_budget_usd=remaining)
            bundles: dict[str, Path | None] = {}
            if stage in (stages.IMPLEMENT, stages.TRIAGE):
                for r in task.repos:
                    res = self.ws.exec(h, ["git", "-C", f"/work/{r.name}", "bundle", "create",
                                           f"/out/{r.name}.bundle", f"{r.base}..HEAD"])
                    if res.exit_code == 0:
                        # The dispatcher works on its own copy; /out stays the agent's.
                        bundles[r.name] = outfiles.copy_in(
                            h.out_dir / f"{r.name}.bundle", sd / "bundles" / f"{r.name}.bundle")
                        if bundles[r.name] is None:
                            del bundles[r.name]
                        continue
                    # git refuses an empty range: either the repository is at base (never
                    # touched, or reverted in this round) or something is wrong.
                    at = self.ws.exec(h, ["git", "-C", f"/work/{r.name}", "rev-parse", "HEAD"])
                    if at.exit_code == 0 and at.stdout.strip() == r.base:
                        bundles[r.name] = None
            return sess, bundles, h.out_dir, started_at
        finally:
            self.ws.stop(h)

    def _implement_round(self, task: Task, rnd: int, feedback: str, from_pushed, clones,
                         heads: dict[str, str], modules: list) -> dict[str, str] | str:
        """One implement or triage session; new heads, or the hand-back result."""
        names = [r.name for r in task.repos]
        stage = stages.TRIAGE if feedback.startswith("# Module tests failed") else stages.IMPLEMENT
        files = {"feedback.md": feedback} if feedback else {}
        sess, bundles, out, _ = self._session_stage(task, rnd, stage, from_pushed, files)
        if sess.handback:
            if stage is stages.TRIAGE and modules:
                # The agent says the failure is not its change: check that on the base commits.
                base_rep = self._baseline(task, rnd, modules)
                return self._handback(task, f"agent question: {sess.handback} | baseline on base: "
                                            f"passed={base_rep.passed}, failed {base_rep.failed}, "
                                            f"errors {base_rep.errors} of {base_rep.run}")
            return self._handback(task, f"agent question: {sess.handback}")
        if sess.timed_out:
            return self._handback(task, f"{stage.name} hit the wall-clock limit")
        if sess.exit_code != 0:
            sub = (sess.result or {}).get("subtype")
            return self._handback(task, f"{stage.name} session failed (exit {sess.exit_code}, {sub})")
        if missing := [n for n in names if n not in bundles]:
            return self._handback(task, f"{stage.name}: no bundle and not at base in {missing}")
        if all(b is None for b in bundles.values()):
            return self._handback(task, f"{stage.name} produced no commits")
        new_heads = dict(heads)
        for n, bundle in bundles.items():
            if bundle is None:      # at base: untouched, or the agent reverted it
                new_heads[n] = task.bases[n]
                continue
            new_heads[n] = gitops.fetch_bundle(clones[n], bundle, f"{task.id}/r{rnd}")
            if not gitops.is_ancestor(clones[n], task.bases[n], new_heads[n]):
                return self._handback(task, f"{n}: result does not descend from the base commit")
        if new_heads == heads:
            return self._handback(task, f"{stage.name} produced no new commits")
        log_event(self.runs, task.id, "commits", round=rnd, shas=new_heads)
        return new_heads

    def _candidate(self, task: Task, rnd: int, cand: dict, clones) -> dict[str, str] | str:
        """Heads from a fixed candidate: full shas that must exist in origin and descend from base."""
        heads = dict(task.bases)
        for n, sha in cand.items():
            if n not in clones or not re.fullmatch(r"[0-9a-f]{40}", str(sha)):
                return self._handback(task, f"candidate: need a full sha for a task repository, got {n}={sha}")
            ok = subprocess.run(["git", "-C", str(clones[n]), "cat-file", "-e", f"{sha}^{{commit}}"],
                                capture_output=True).returncode == 0
            if not ok:
                return self._handback(task, f"candidate: {n} {sha[:12]} not found in origin")
            if not gitops.is_ancestor(clones[n], task.bases[n], sha):
                return self._handback(task, f"candidate: {n} {sha[:12]} does not descend from base")
            heads[n] = sha
        write_json(stage_dir(self.runs, task.id, rnd, "candidate") / "candidate.json",
                   {"source": "fixed candidate from task meta, no agent session", "shas": heads})
        log_event(self.runs, task.id, "commits", round=rnd, shas=heads, source="candidate")
        return heads

    def _reject(self, task: Task, reasons: list[str]) -> str:
        """Verdict REJECTED for a fixed candidate: a valid check failed on it."""
        first = [r.splitlines()[0] for r in reasons]
        write_json(self.runs / task.id / "rejected.json", {"verdict": "REJECTED", "reasons": reasons})
        return self._handback(task, "REJECTED (fixed candidate): " + "; ".join(first))

    def _holdout_stage(self, task: Task, rnd: int, from_pushed, g, heads) -> dict[str, bool] | str:
        """Hidden tests in a fresh workspace: per test id, or the hand-back result."""
        self._gate(task)
        sd = stage_dir(self.runs, task.id, rnd, "holdout")
        h = self.ws.start(task, f"{self.run_prefix}{task.id}-r{rnd}-holdout", from_pushed, {}, sd / "out")
        try:
            hold = self.ad.run_holdouts(self.ws, h, task, g.modules, heads,
                                        self.cfg.limits["holdout_wall_s"])
        finally:
            self.ws.stop(h)
        write_json(sd / "holdouts.json", hold)
        if not hold or "holdout-run" in hold:
            # The run itself is not trusted (no summary, wrong sha, hidden tests did not
            # run): nothing the agent can fix from a test id, so a person looks.
            return self._handback(task, "holdout run produced no trusted result "
                                        f"(see {sd.relative_to(self.runs)})")
        return hold

    def review_queue(self) -> list[str]:
        """Tasks waiting for a person: ready (state review) and no outcome.json yet."""
        out = []
        if not self.runs.exists():
            return out
        for d in sorted(p for p in self.runs.iterdir() if p.is_dir() and not p.name.startswith("_")):
            st = d / "state.json"
            if st.exists() and json.loads(st.read_text()).get("state") == "review" \
                    and not (d / "outcome.json").exists():
                out.append(d.name)
        return out

    def decide(self, task_id: str, accept: bool, by: str, note: str = "") -> dict:
        """A person's decision on a ready task, bound to the shas that were reviewed (5.3)."""
        d = self.runs / task_id
        state = json.loads((d / "state.json").read_text()) if (d / "state.json").exists() else {}
        if state.get("state") != "review":
            raise ValueError(f"{task_id} is not waiting for a decision (state {state.get('state')})")
        if (d / "outcome.json").exists():
            raise ValueError(f"{task_id} already has a decision: {d / 'outcome.json'}")
        if not by.strip():
            raise ValueError("a decision needs the person who takes it")
        outcome = {"accepted": accept, "by": by, "note": note, "at": now(),
                   "shas": state.get("shas"), "pr": state.get("pr")}
        with open(d / "outcome.json", "x") as fh:      # never overwrite a decision
            fh.write(json.dumps(outcome, indent=2, ensure_ascii=False))
        log_event(self.runs, task_id, "decision", accepted=accept, by=by, shas=state.get("shas"))
        try:   # the decision file is the record; the tracker update is best effort
            task = self.tracker.get(task_id)
            self.tracker.note(task, f"{'Accepted' if accept else 'Declined'} by {by} at "
                                    f"{evidence.short(state.get('shas') or {})}: {note}")
            self.tracker.set_state(task, "Done" if accept else "Handed back")
        except Exception:
            pass
        return outcome

    def _handback(self, task: Task, reason: str) -> str:
        log_event(self.runs, task.id, "handback", reason=reason)
        self.tracker.note(task, f"Handed back: {reason}")
        self.tracker.set_state(task, "Handed back")
        set_state(self.runs, task.id, "handed_back", reason=reason)
        return "handed_back"

    # -- one task ----------------------------------------------------------------------------
    def run_task(self, task: Task) -> str:
        """One task, one run at a time (review 19.12, B9): a lock per task, and only a task the
        tracker holds as Confirmed may start."""
        state_of = getattr(self.tracker, "state", None)
        if state_of is not None:
            st = state_of(task.id)
            if st != "Confirmed":
                return f"not startable: tracker state is {st} (needs Confirmed)"
        lock = self.runs / task.id / ".lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            pid = lock.read_text().strip() if lock.exists() else ""
            if pid.isdigit() and _alive(int(pid)):
                return f"busy: another run of {task.id} holds {lock} (pid {pid})"
            lock.unlink(missing_ok=True)          # stale lock of a process that died
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        try:
            return self._run_task(task)
        finally:
            lock.unlink(missing_ok=True)

    def _run_task(self, task: Task) -> str:
        L = self.cfg.limits
        try:
            self._gate(task, new_start=True)
        except Stopped as exc:
            return f"stopped: {exc}"
        limit = L.get("review_queue_limit")
        queue = [t for t in self.review_queue() if t != task.id]
        if limit and len(queue) >= limit:
            # People are the bottleneck: no new work while their queue is full. The task stays
            # Confirmed and starts once a decision frees a place (checklist 8.1).
            log_event(self.runs, task.id, "waiting", reason="review queue full", queue=queue, limit=limit)
            return f"waiting: review queue full ({len(queue)}/{limit}: {', '.join(queue)})"
        acs = specgate.criteria(task.spec.read_text())
        if L.get("spec_gate", True):
            bad = specgate.problems(task.spec.read_text())
            if bad:   # before claim: no start is counted, no session runs
                return self._handback(task, "spec not ready: " + "; ".join(bad))
        if L.get("holdouts_required", True) and not task.holdouts:
            # Holdouts are the main proof (decision 4): without them no round can ever be ready.
            return self._handback(task, "no hidden tests for this task (store/holdouts/<id>/)")
        spec_bytes = task.spec.read_bytes()
        digest = hashlib.sha256(spec_bytes).hexdigest()
        if L.get("spec_approval", True):
            # A person approves one version of the spec; an edit after that voids the approval.
            if not task.spec_sha256:
                return self._handback(task, "spec has no approved hash (python3 -m core.dispatcher "
                                            f"approve {task.id} --by <name>)")
            if task.spec_sha256 != digest:
                return self._handback(task, f"spec changed after approval: approved "
                                            f"{task.spec_sha256[:12]}, now {digest[:12]}")
        if L.get("holdout_ac_coverage", True) and task.holdouts:
            # Every criterion has a hidden test that checks it, or a person said why it cannot.
            gaps = evidence.ac_coverage(list(acs), self.ad.holdout_criteria(task),
                                        evidence.load_review_only(task.holdouts))
            if gaps:
                return self._handback(task, "holdouts do not cover the spec: " + "; ".join(gaps))
        bad = policy.problems(task.exceptions, {r["id"] for r in self.rules.get("rule", [])})
        if bad:   # an exception is a person's decision; a broken one is not applied silently
            return self._handback(task, "policy exceptions: " + "; ".join(bad))
        self.tracker.claim(task)
        # A new run must not inherit the previous run's verdicts or a person's decision on it.
        prev = [f for f in ("outcome.json", "rejected.json", "evidence.json")
                if (self.runs / task.id / f).exists()]
        if prev:
            arch = self.runs / task.id / "archive" / now().replace(":", "")
            arch.mkdir(parents=True, exist_ok=True)
            for f in prev:
                (self.runs / task.id / f).rename(arch / f)
        # Every stage reads this snapshot, never the live store file.
        snap = self.runs / task.id / "spec.approved.md"
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_bytes(spec_bytes)
        task = dataclasses.replace(task, spec=snap)
        write_json(self.runs / task.id / "claim.json",
                   {"at": now(), "bases": task.bases, "spec_sha256": digest,
                    "exceptions": task.exceptions})
        log_event(self.runs, task.id, "claim", bases=task.bases, spec_sha256=digest)
        set_state(self.runs, task.id, "in_progress")
        try:
            return self._run_claimed(task, acs)
        except OverBudget as exc:
            return self._handback(task, str(exc))
        except Stopped as exc:
            # The task goes back to the queue; a later run starts again from base (decision 17).
            set_state(self.runs, task.id, "paused", reason=str(exc))
            self._quietly(self.tracker.note, task, f"Paused: {exc}. Restarts from base when resumed.")
            self._quietly(self.tracker.set_state, task, "Confirmed")
            return f"stopped: {exc}"
        except Exception as exc:     # docker, git, push, unsafe /out file: never leave it In Progress
            log_event(self.runs, task.id, "error", error=f"{type(exc).__name__}: {exc}")
            try:
                return self._handback(task, f"factory error: {type(exc).__name__}: {str(exc)[:500]}")
            except Exception:
                set_state(self.runs, task.id, "error", reason=str(exc)[:500])
                raise

    @staticmethod
    def _quietly(fn, *args) -> None:
        try:
            fn(*args)
        except Exception:
            pass

    def _run_claimed(self, task: Task, acs: dict[str, str]) -> str:
        L = self.cfg.limits
        branch = f"factory/{task.id}"
        names = [r.name for r in task.repos]
        clones: dict[str, Path] = {}
        pushed: dict[str, Path] = {}
        for r in task.repos:
            clones[r.name] = gitops.prepare_clone(r.origin, self.work / task.id / r.name / "clone")
            pushed[r.name] = self.work / task.id / r.name / "pushed.git"
            if not pushed[r.name].exists():
                subprocess.run(["git", "init", "-q", "--bare", str(pushed[r.name])], check=True)
                gitops.git(clones[r.name], "push", "-q", str(pushed[r.name]), f"{r.base}:refs/heads/base")
            # Every run starts clean at base: commits of an earlier, handed-back run of this task
            # must never count as work of this one.
            gitops.push(clones[r.name], pushed[r.name], r.base, branch)
        # Every workspace after claim starts from the dispatcher's pushed branches, never from
        # the agent's tree. A repository without commits stays at its base on that branch.
        from_pushed = {n: (pushed[n], branch) for n in names}
        heads = dict(task.bases)
        feedback = ""
        review_rounds = test_rounds = 0
        rnd = last_round(self.runs / task.id)   # a re-run continues numbering: no proof is overwritten
        modules: list = []
        # Fixed candidate (meta.candidate = {repo: sha in origin}): no implement session and no
        # fix rounds. Every check runs once; any failure is the verdict REJECTED. This is how the
        # factory proves it blocks a known defect, and that it accepts the fixed version.
        cand = task.meta.get("candidate")
        # meta.start = {repo: sha}: the first round is someone else's change (a known defect, a
        # half-done branch); every later round is the agent fixing it under the normal rules.
        start = None if cand else task.meta.get("start")
        rejected: list[str] = []
        first = True
        while True:
            rnd += 1
            if cand:
                if feedback:      # a check failed: no fix round for a fixed candidate
                    return self._reject(task, [feedback.strip()])
                got = self._candidate(task, rnd, cand, clones)
            elif start and first:
                got = self._candidate(task, rnd, start, clones)
            else:
                got = self._implement_round(task, rnd, feedback, from_pushed, clones, heads, modules)
            if isinstance(got, str):
                return got        # already handed back
            heads = got
            first = False

            # risk and size, over every repository of the task
            changes = [c for r in task.repos
                       for c in gitops.changes(clones[r.name], r.base, heads[r.name], r.name)]
            split = {r.name: self.ad.modules_of(r.name, clones[r.name], heads[r.name])
                     for r in task.repos}
            extra = [self._scoped(r.name, chk) for r in task.repos
                     for chk in self.ad.extra_checks(r.name, clones[r.name], r.base, heads[r.name])]
            g = guards.check(changes, self.rules, lambda repo, paths: split[repo](paths), extra,
                             L["max_changed_lines"], L["max_modules"], L.get("max_repos", 3),
                             exceptions=task.exceptions)
            for r in task.repos:   # commit messages and authors leave the factory too
                if heads[r.name] != r.base:
                    log = gitops.git(clones[r.name], "log", "--format=%an %ae%n%B",
                                     f"{r.base}..{heads[r.name]}")
                    g.reasons += guards.private_hits(self.rules["private"], f"{r.name}: commit messages",
                                                     log.splitlines())
            g.ok = g.ok and not any(x.startswith("private_terms") for x in g.reasons)
            write_json(stage_dir(self.runs, task.id, rnd, "guard") / "guard.json", g.to_dict())
            diff = self._write_diffs(task, rnd, clones, heads)
            if not g.ok:
                return self._handback(task, "risk/size guard: " + "; ".join(g.reasons))
            modules = g.modules
            for n in names:
                gitops.push(clones[n], pushed[n], heads[n], branch)

            # lint + module tests, fresh workspace from the pushed branches
            self._gate(task)
            sd = stage_dir(self.runs, task.id, rnd, "test")
            h = self.ws.start(task, f"{self.run_prefix}{task.id}-r{rnd}-test", from_pushed, {}, sd / "out")
            try:
                lint_ok, lint_log = self.ad.lint(self.ws, h, g.modules)
                (sd / "lint.log").write_text(lint_log)
                report = self.ad.run_tests(self.ws, h, g.modules, heads, L["test_wall_s"])
            finally:
                self.ws.stop(h)
            write_json(sd / "report.json", report.__dict__)
            if not (lint_ok and report.passed and report.built_sha == heads):
                test_rounds += 1
                if test_rounds > L["test_rounds"]:
                    return self._handback(task, "module tests or lint still fail after "
                                                f"{L['test_rounds']} fix rounds")
                feedback = ("# Module tests failed\n\n"
                            f"lint ok: {lint_ok}\nsummary present: {report.has_summary}\n"
                            f"failed {report.failed}, errors {report.errors} of {report.run}\n\n"
                            f"Lint output:\n```\n{lint_log[-4000:]}\n```\n\n"
                            f"Test log tail:\n```\n{_tail(report.log)}\n```\n")
                continue

            # holdouts right after the module tests: exact expected values, before any paid review
            if "holdouts" in self.disabled or not task.holdouts:
                hold = {}         # switched off, or this task has none (holdouts_required = false)
            else:
                hold = self._holdout_stage(task, rnd, from_pushed, g, heads)
                if isinstance(hold, str):
                    return hold
            if hold:
                failed = sorted(k for k, ok in hold.items() if not ok)
            else:
                failed = []
            if failed and cand:
                # Proof mode: recorded, and the review passes still run, so the proof shows each
                # check that blocked the candidate. A normal task goes back to the agent here.
                rejected.append("hidden tests failed: " + ", ".join(failed))
            elif failed:
                review_rounds += 1
                if review_rounds >= L["review_rounds"]:
                    return self._handback(task, f"holdouts still fail after {review_rounds} rounds")
                feedback = "# Acceptance checks not met\n\n" + "\n".join(f"- {k}" for k in failed)
                continue
            # review passes, each a fresh workspace from the pushed branches with its own checklist
            verdicts = []
            passes = [p for p in self.cfg.review_passes
                      if "reviews" not in self.disabled and f"review:{p}" not in self.disabled]
            for rv in passes:
                sess, _, out, ws_at = self._session_stage(
                    task, rnd, stages.REVIEW, from_pushed, {"diff.patch": diff},
                    run_name=f"review-{rv}",
                    extra=f"Review pass: {rv}\n" + "".join(
                        f"Reviewed commit: {n} {heads[n]}\n" for n in names),
                    appendix=stages.review_checklist(self.cfg.root, rv))
                raw = stages.verdict_from_session(sess.result)
                if sess.exit_code != 0 or raw is None:
                    return self._handback(task, f"reviewer {rv} produced no verdict")
                v, err = stages.validate_verdict(raw, rv, names)
                if err:
                    return self._handback(task, f"reviewer {rv}: {err}")
                # The fact behind "reviewed this sha": where the dispatcher's workspace stood.
                v["workspace_commits"] = ws_at
                if ws_at != heads:
                    return self._handback(task, f"reviewer {rv} workspace started at "
                                                f"{evidence.short(ws_at)}, not {evidence.short(heads)}")
                write_json(stage_dir(self.runs, task.id, rnd, f"review-{rv}") / "verdict.json", v)
                verdicts.append(v)
            stale = [v["reviewer"] for v in verdicts if v["commits"] != heads]
            if stale:
                return self._handback(task, f"reviewers {stale} did not review {evidence.short(heads)}")
            blocking = [(v["reviewer"], f) for v in verdicts for f in evidence.blocking_findings(v)]
            spec_v = next((v for v in verdicts if v["reviewer"] == "spec"), None)
            if spec_v is not None:
                blocking += [("spec", {"severity": "important", "criterion": ac,
                                       "summary": f"criterion is {st}"})
                             for ac, st in evidence.criteria_gaps(spec_v, acs)]
            if blocking and cand:
                rejected.append("review findings: " + "; ".join(
                    f"[{f['severity']}] {(f['criterion'] + ': ') if f.get('criterion') else ''}{f.get('summary')} ({r})"
                    for r, f in blocking))
            elif blocking:
                review_rounds += 1
                if review_rounds >= L["review_rounds"]:
                    return self._handback(task, f"review findings remain after {review_rounds} rounds")
                feedback = "# Review findings to fix\n\n" + "\n".join(
                    f"- [{f['severity']}] {f.get('file')}:{f.get('line')} {f.get('summary')}"
                    f" ({f.get('criterion', '-')}, {r})" for r, f in blocking)
                continue

            # ready: decided on the facts collected above, nothing else
            pr = self.open_pr(task, heads, branch)
            facts = evidence.Facts(sha=heads, guard_ok=g.ok, lint_ok=lint_ok, tests=report,
                                   verdicts=verdicts, holdouts=hold, pr=pr,
                                   review_passes=passes, criteria=list(acs),
                                   disabled=sorted(self.disabled | ({"holdouts"} if not task.holdouts else set())),
                                   holdout_criteria=self.ad.holdout_criteria(task),
                                   review_only=evidence.load_review_only(task.holdouts),
                                   require_ac_coverage=L.get("holdout_ac_coverage", True)
                                   and "holdouts" not in self.disabled)
            decision = evidence.decide(facts)
            evidence.write_proof_pack(self.runs / task.id, facts, decision,
                                      {"rounds": rnd, "branch": branch, "repos": names,
                                       "candidate": bool(cand),
                                       "criteria_evidence": evidence.ac_results(facts),
                                       "exceptions": task.exceptions, "guard_waived": g.waived,
                                       "spec_sha256": hashlib.sha256(task.spec.read_bytes()).hexdigest()})
            if rejected:
                return self._reject(task, rejected)
            if not decision.ready:
                return self._handback(task, "not ready: " + "; ".join(decision.missing))
            self.tracker.note(task, f"Ready for review: {pr} at {evidence.short(heads)}")
            self.tracker.set_state(task, "Review")
            set_state(self.runs, task.id, "review", shas=heads, pr=pr)
            log_event(self.runs, task.id, "ready", shas=heads, pr=pr)
            return "review"

    @staticmethod
    def _scoped(repo: str, check):
        """An adapter check written for one repository sees only that repository's changes."""
        return lambda changes: check([c for c in changes if c.repo == repo])

    def _write_diffs(self, task: Task, rnd: int, clones: dict[str, Path], heads: dict[str, str]) -> str:
        """runs/<task>/r<N>/diff-<repo>.patch per repository, and diff.patch with all of them.

        Reviewers get the combined file: links between repositories are only visible together.
        """
        d = self.runs / task.id / f"r{rnd}"
        d.mkdir(parents=True, exist_ok=True)
        parts = []
        for r in task.repos:
            text = gitops.diff_text(clones[r.name], r.base, heads[r.name])
            (d / f"diff-{r.name}.patch").write_text(text)
            if len(task.repos) == 1:
                parts.append(text)
            elif text:
                parts.append(f"### repository {r.name} (/work/{r.name})\n{text}")
        combined = "\n".join(parts)
        (d / "diff.patch").write_text(combined)
        return combined

    def _baseline(self, task: Task, rnd: int, modules: list):
        """Run the same module tests on the base commits. Without this, "flaky" does not exist."""
        sd = stage_dir(self.runs, task.id, rnd, "baseline")
        sources = {r.name: (r.origin, r.base) for r in task.repos}
        h = self.ws.start(task, f"{self.run_prefix}{task.id}-r{rnd}-baseline", sources, {}, sd / "out")
        try:
            rep = self.ad.run_tests(self.ws, h, modules, task.bases, self.cfg.limits["test_wall_s"])
        finally:
            self.ws.stop(h)
        write_json(sd / "report.json", rep.__dict__)
        return rep

    def open_pr(self, task: Task, heads: dict[str, str], branch: str) -> str | None:
        # P0b replay and local smoke tasks: no external writes, the branch in pushed.git is the PR
        kind = "replay" if task.meta.get("replay") else "local" if task.meta.get("local") else None
        if kind:
            at = ",".join(f"{n}:{s[:12]}" for n, s in sorted(heads.items()))
            return f"{kind}://{task.id}/{branch}@{at}"
        return None   # P1: one GitHub PR per repository via the adapter; until then not ready

    def run_once(self) -> str | None:
        task = self.tracker.next_task()
        return self.run_task(task) if task else None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def last_round(task_dir: Path) -> int:
    nums = [int(p.name[1:]) for p in task_dir.glob("r*") if p.is_dir() and p.name[1:].isdigit()]
    return max(nums, default=0)


def _tail(path: str | None, n: int = 6000) -> str:
    if not path or not Path(path).exists():
        return "(no log)"
    return Path(path).read_text(errors="replace")[-n:]


def load_adapter(cfg: Config) -> Adapter:
    return importlib.import_module(f"adapters.{cfg.adapter}").make(cfg)


def _what_is_signed(d: Dispatcher, args) -> str:
    """What the person reads before typing the task id."""
    tid = args.task_id
    if args.cmd == "approve":
        spec = d.cfg.path("store") / "specs" / tid / "spec.md"
        text = spec.read_text(encoding="utf-8")
        return (f"{text}\n---\nApprove spec {spec} (sha256 {hashlib.sha256(text.encode()).hexdigest()[:12]}) "
                f"for task {tid} as {args.by}?")
    if args.cmd == "except":
        return (f"Lift guard rule {args.rule} for task {tid} in {', '.join(args.path)} "
                f"(repository {args.repo}) until {args.expires}, as {args.by}?\nReason: {args.reason}")
    st = d.runs / tid / "state.json"
    ev = d.runs / tid / "evidence.json"
    state = json.loads(st.read_text()) if st.exists() else {}
    dec = (json.loads(ev.read_text()).get("decision") or {}) if ev.exists() else {}
    return (f"Task {tid}: state {state.get('state')}, shas {state.get('shas')}\n"
            f"Factory: ready={dec.get('ready')} missing={dec.get('missing')}\nProof pack: {d.runs / tid}\n"
            f"{'Accept' if args.accept else 'Decline'} as {args.by}?")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dispatcher")
    ap.add_argument("--root", default=".")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("once", help="take the next AI-ready task and run it")
    t = sub.add_parser("task", help="run one task by id")
    t.add_argument("task_id")
    s = sub.add_parser("serve", help="poll the tracker")
    s.add_argument("--interval", type=int, default=60)
    x = sub.add_parser("except", help="a person lifts one guard rule for named paths of a task")
    x.add_argument("task_id")
    x.add_argument("--rule", required=True)
    x.add_argument("--path", action="append", required=True, help="file path or pattern; repeat")
    x.add_argument("--reason", required=True)
    x.add_argument("--by", required=True, help="who approves")
    x.add_argument("--expires", required=True, help="YYYY-MM-DD")
    x.add_argument("--repo", default="repo")
    dc = sub.add_parser("decide", help="a person accepts or declines a ready task (frees a review place)")
    dc.add_argument("task_id")
    g = dc.add_mutually_exclusive_group(required=True)
    g.add_argument("--accept", action="store_true")
    g.add_argument("--reject", action="store_true")
    dc.add_argument("--by", required=True)
    dc.add_argument("--note", default="")
    sub.add_parser("queue", help="tasks waiting for a person's decision")
    a = sub.add_parser("approve", help="a person approves the current spec and releases the task")
    a.add_argument("task_id")
    a.add_argument("--by", required=True, help="who approves")
    args = ap.parse_args(argv)
    cfg = Config.load(Path(args.root))
    d = Dispatcher(cfg, load_adapter(cfg))
    if args.cmd in ("approve", "except", "decide"):
        why = human.confirm(args.task_id, _what_is_signed(d, args))
        if why:
            print(why, file=sys.stderr)
            return 3
    if args.cmd == "decide":
        print(json.dumps(d.decide(args.task_id, args.accept, args.by, args.note), indent=2, ensure_ascii=False))
    elif args.cmd == "queue":
        q = d.review_queue()
        print(f"{len(q)}/{cfg.limits.get('review_queue_limit')} waiting for a decision: {', '.join(q) or '-'}")
    elif args.cmd == "except":
        e = {"rule": args.rule, "repo": args.repo, "paths": args.path, "reason": args.reason,
             "approved_by": args.by, "expires": args.expires}
        bad = policy.problems([e], {r["id"] for r in d.rules.get("rule", [])})
        if bad:
            print("; ".join(bad), file=sys.stderr)
            return 2
        print(json.dumps(d.tracker.add_exception(args.task_id, args.rule, args.path, args.reason,
                                                 args.by, args.expires, args.repo), indent=2))
    elif args.cmd == "approve":
        print(d.tracker.approve(args.task_id, args.by))
    elif args.cmd == "once":
        print(d.run_once() or "no task")
    elif args.cmd == "task":
        print(d.run_task(d.tracker.get(args.task_id)))
    else:
        while True:
            try:
                print(d.run_once() or "idle", flush=True)
            except Exception as exc:  # keep the service alive; the failure is in the task log
                print(f"error: {exc}", file=sys.stderr, flush=True)
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
