import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.config import Config
from core.dispatcher import Dispatcher
from core.guards import Module
from core.interfaces import RepoRef, Task
from tests.fakes import FakeOdooAdapter, FakeWorkspace, answer, make_repo, session_result, sh

ROOT = Path(__file__).resolve().parent.parent


def commit(h, path, text, msg="[IMP] m1: change", repo=None):
    r = h.repos[repo] if repo else h.repo
    f = r / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    sh("git", "add", "-A", cwd=r)
    sh("git", "commit", "-q", "-m", msg, cwd=r)


def heads_of(h):
    return {n: sh("git", "rev-parse", "HEAD", cwd=r).strip() for n, r in h.repos.items()}


def verdict(h, findings=(), commits=None):
    """One repository: the plain `commit` form; several: `commits` per repository."""
    heads = commits or heads_of(h)
    key = {"commit": heads["repo"]} if list(heads) == ["repo"] else {"commits": heads}
    answer(h, {**key, "findings": list(findings), "criteria": {"AC-1": "met"}})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "factory"
        root.mkdir()
        shutil.copy(ROOT / "factory.toml", root / "factory.toml")
        shutil.copytree(ROOT / "stages", root / "stages")
        (root / "control").mkdir()
        self.cfg = Config.load(root)
        src = self.tmp / "src"
        base = make_repo(src)
        origin = self.tmp / "origin.git"
        sh("git", "clone", "-q", "--bare", str(src), str(origin))
        spec = self.tmp / "spec.md"
        spec.write_text("# Task\n\n- AC-1: field x exists\n")
        self.task = Task(id="t1", title="Add x", spec=spec, origin=origin, base=base, meta={"replay": True})
        self.approve()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def approve(self):
        """What `dispatcher approve` records: the hash of the spec as it is now."""
        self.task.spec_sha256 = hashlib.sha256(self.task.spec.read_bytes()).hexdigest()

    def run_with(self, agent, holdouts_ok=True, holdouts=True):
        if self.task.spec_sha256 is None:
            self.approve()
        if holdouts and self.task.holdouts is None:   # the fake adapter plays the hidden tests
            self.task.holdouts = self.tmp / "holdouts"
            self.task.holdouts.mkdir(exist_ok=True)
        ws = FakeWorkspace(self.tmp / "ws", agent)
        ad = FakeOdooAdapter(self.cfg, ws, holdouts_ok)
        d = Dispatcher(self.cfg, ad)
        return d.run_task(self.task), ad, ws


class DispatcherTest(Base):
    def test_happy_path_reaches_review_with_proof_pack(self):
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            elif stage == "review":
                self.assertTrue((h.task_dir / "diff.patch").exists())
                self.assertFalse((h.task_dir / "feedback.md").exists())
                verdict(h)
            return session_result()

        result, ad, ws = self.run_with(agent)
        self.assertEqual(result, "review")
        ev = json.loads((self.cfg.path("runs") / "t1" / "evidence.json").read_text())
        self.assertTrue(ev["decision"]["ready"], ev["decision"]["missing"])
        for v in ev["facts"]["verdicts"]:
            self.assertEqual(v["workspace_commits"], ev["facts"]["sha"])
        self.assertIn("Review", ad.tracker.states)
        reviews = [r for r in ws.started if "review" in r]
        self.assertEqual(reviews, ["t1-r1-review-spec", "t1-r1-review-security",
                                   "t1-r1-review-architecture"])
        costs = list((self.cfg.path("runs") / "t1").glob("r1/*/cost.json"))
        self.assertEqual(len(costs), 4)   # implement + 3 review passes

    def test_verdict_file_in_out_is_ignored(self):
        """Code of the change could write /out/verdict.json; only the session's answer counts."""
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                (h.out_dir / "verdict.json").write_text(json.dumps(
                    {"commits": heads_of(h), "findings": [], "criteria": {"AC-1": "met"}}))
            return session_result()     # no final answer

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("produced no verdict", ad.tracker.notes[-1])

    def test_reviewed_sha_is_where_the_workspace_started(self):
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                verdict(h)
            return session_result()

        ws = FakeWorkspace(self.tmp / "ws", agent)
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir()
        ad = FakeOdooAdapter(self.cfg, ws)
        real_start = ws.start

        def stale_review(task, run_id, sources, mounts, out_dir, session=False):   # review gets base
            if "review" in run_id:
                sources = {n: (task.repos[0].origin, task.base) for n in sources}
            return real_start(task, run_id, sources, mounts, out_dir, session)
        ws.start = stale_review
        result = Dispatcher(self.cfg, ad).run_task(self.task)
        self.assertEqual(result, "handed_back")
        self.assertIn("workspace started at", ad.tracker.notes[-1])

    def test_reviewer_cannot_run_code(self):
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                self.assertIn("Reviewed commit: repo ", prompt)
                verdict(h)
            return session_result()

        _, _, ws = self.run_with(agent)
        impl, *reviews = ws.claude_argv
        self.assertNotIn("--tools", impl)
        for argv in reviews:
            self.assertEqual(argv[argv.index("--tools") + 1], "Read,Grep,Glob")
            self.assertIn("--json-schema", argv)
            self.assertIn("--max-budget-usd", argv)

    def test_revert_of_one_repository_is_kept(self):
        bases = self.two_repo_task()
        n = {"i": 0}
        seen = []

        def agent(stage, h, prompt):
            if stage == "implement":
                n["i"] += 1
                if n["i"] == 1:
                    commit(h, "m1/models/x.py", "x = 1\n", repo="core")
                    commit(h, "addons/sub/c1/models/y.py", "y = 1\n", repo="client")
                else:   # the reviewer asked to drop the client change
                    sh("git", "reset", "-q", "--hard", bases["client"], cwd=h.repos["client"])
                    commit(h, "m1/models/x.py", "x = 2\n", repo="core")
            else:
                seen.append(heads_of(h)["client"] == bases["client"])
                bad = [{"severity": "important", "file": "y.py", "line": 1, "summary": "drop it"}]
                verdict(h, [] if n["i"] > 1 else bad)
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertEqual(seen, [False] * 3 + [True] * 3)
        ev = json.loads((self.cfg.path("runs") / "t2" / "evidence.json").read_text())
        self.assertEqual(ev["facts"]["sha"]["client"], bases["client"])

    def test_holdout_import_survives_a_hostile_init(self):
        """The real Odoo adapter places a hidden test; the agent's __init__.py cannot swallow it."""
        from adapters.odoo import OdooAdapter
        hold = self.tmp / "hold" / "m1" / "tests"
        hold.mkdir(parents=True)
        (hold / "test_hidden.py").write_text("class TestH:\n    def test_ac1(self):\n        pass\n")
        self.task.holdouts = self.tmp / "hold"
        ws = FakeWorkspace(self.tmp / "ws", None)
        h = ws.start(self.task, "h", {"repo": (self.task.repos[0].origin, self.task.base)}, {}, self.tmp / "o")
        (h.repo / "m1/tests/__init__.py").write_text("from . import test_m1\ndel test_m1  # end")
        ad = OdooAdapter(self.cfg, workspace=ws, tracker=object())
        ad._odoo = lambda *a, **k: ("", self.tmp / "x.log")
        ad.run_holdouts(ws, h, self.task, [Module("m1", "m1")], {"repo": self.task.base}, 10)
        init = (h.repo / "m1/tests/__init__.py").read_text().splitlines()
        self.assertEqual(init[-1], "from . import test_hidden")
        self.assertIn("del test_m1  # end", init)
        self.assertTrue((h.repo / "m1/tests/test_hidden.py").exists())

    def test_review_pass_gets_its_checklist(self):
        seen = {}

        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                name = prompt.split("Review pass: ", 1)[1].split("\n", 1)[0]
                seen[name] = prompt
                verdict(h)
            return session_result()

        self.run_with(agent)
        self.assertIn("## Checklist: security", seen["security"])
        self.assertNotIn("## Checklist: security", seen["spec"])

    def test_spec_not_ready_never_starts(self):
        self.task.spec.write_text("# Task\n\n- AC-1: TODO (a person writes these)\n")
        result, ad, ws = self.run_with(lambda *a: session_result())
        self.assertEqual(result, "handed_back")
        self.assertIn("spec not ready", ad.tracker.notes[-1])
        self.assertEqual(ws.started, [])
        self.assertFalse((self.cfg.path("runs") / "t1" / "claim.json").exists())

    def test_spec_without_approval_never_starts(self):
        self.task.spec_sha256 = ""
        ws = FakeWorkspace(self.tmp / "ws", lambda *a: session_result())
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir()
        ad = FakeOdooAdapter(self.cfg, ws)
        self.assertEqual(Dispatcher(self.cfg, ad).run_task(self.task), "handed_back")
        self.assertIn("no approved hash", ad.tracker.notes[-1])
        self.assertEqual(ws.started, [])

    def test_spec_changed_after_approval_never_starts(self):
        """Course 1.1: approve, then widen the requirement; the old approval is void."""
        self.task.spec.write_text(self.task.spec.read_text() + "- AC-2: field y exists as well\n")
        result, ad, ws = self.run_with(lambda *a: session_result())
        self.assertEqual(result, "handed_back")
        self.assertIn("spec changed after approval", ad.tracker.notes[-1])
        self.assertEqual(ws.started, [])
        self.assertFalse((self.cfg.path("runs") / "t1" / "claim.json").exists())

    def test_stages_read_the_approved_snapshot(self):
        """An edit of the store file during the run never reaches a stage."""
        seen = []

        def agent(stage, h, prompt):
            seen.append((h.task_dir / "spec.md").read_text())
            if stage == "implement":
                self.task.spec.write_text("# Task\n\n- AC-1: something else entirely now\n")
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                verdict(h)
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertTrue(all("field x exists" in s for s in seen), seen)
        claim = json.loads((self.cfg.path("runs") / "t1" / "claim.json").read_text())
        self.assertEqual(claim["spec_sha256"], self.task.spec_sha256)

    def test_spec_criterion_without_hidden_test_never_starts(self):
        self.task.spec.write_text(self.task.spec.read_text() + "- AC-2: field y exists as well\n")
        self.approve()
        result, ad, ws = self.run_with(lambda *a: session_result())
        self.assertEqual(result, "handed_back")
        self.assertIn("holdouts do not cover the spec: no hidden test for AC-2", ad.tracker.notes[-1])
        self.assertEqual(ws.started, [])
        self.assertFalse((self.cfg.path("runs") / "t1" / "claim.json").exists())

    def test_review_only_criterion_is_recorded_in_the_proof(self):
        self.task.spec.write_text(self.task.spec.read_text() + "- AC-2: the form looks right on mobile\n")
        self.approve()
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir()
        (self.task.holdouts / "criteria.toml").write_text('[review_only]\n"AC-2" = "visual, no UI check yet"\n')

        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                answer(h, {"commit": heads_of(h)["repo"], "findings": [],
                           "criteria": {"AC-1": "met", "AC-2": "met"}})
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        ev = json.loads((self.cfg.path("runs") / "t1" / "evidence.json").read_text())
        self.assertEqual(ev["criteria_evidence"]["AC-1"],
                         {"holdouts": ["m1:TestHidden.test_ac1"], "passed": True})
        self.assertEqual(ev["criteria_evidence"]["AC-2"], {"review_only": "visual, no UI check yet"})

    def test_budget_cap_hands_back(self):
        self.cfg.data["limits"]["task_budget_usd"] = 15.0

        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                verdict(h)
            return session_result(cost=10.0)

        result, ad, ws = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("budget spent", ad.tracker.notes[-1])
        self.assertEqual(ws.started[-1], "t1-r1-review-spec")   # security pass never started

    def test_spec_pass_criterion_not_met_goes_back(self):
        n = {"i": 0}

        def agent(stage, h, prompt):
            if stage == "implement":
                n["i"] += 1
                if n["i"] == 2:
                    self.assertIn("AC-1", (h.task_dir / "feedback.md").read_text())
                commit(h, "m1/models/x.py", f"x = {n['i']}\n")
            else:
                head = sh("git", "rev-parse", "HEAD", cwd=h.repo).strip()
                mark = "met" if n["i"] > 1 else "unclear"
                answer(h, {"commit": head, "findings": [], "criteria": {"AC-1": mark}})
            return session_result()

        result, _, _ = self.run_with(agent)
        self.assertEqual(result, "review")
        self.assertEqual(n["i"], 2)

    def two_repo_task(self):
        bases = {}
        repos = []
        for name, module in (("core", "m1"), ("client", "addons/sub/c1")):
            src = self.tmp / f"src-{name}"
            bases[name] = make_repo(src, module)
            origin = self.tmp / f"{name}.git"
            sh("git", "clone", "-q", "--bare", str(src), str(origin))
            repos.append(RepoRef(name, origin, bases[name]))
        self.task = Task(id="t2", title="Two repos", spec=self.task.spec, repos=repos,
                         meta={"replay": True})
        return bases

    def test_two_repositories_full_flow(self):
        self.two_repo_task()
        seen = {}

        def agent(stage, h, prompt):
            if stage == "implement":
                self.assertEqual(sorted(h.repos), ["client", "core"])
                commit(h, "m1/models/x.py", "x = 1\n", repo="core")
                commit(h, "addons/sub/c1/models/y.py", "y = 1\n", repo="client")
            else:
                seen["diff"] = (h.task_dir / "diff.patch").read_text()
                self.assertIn("Repository: /work/client", prompt)
                verdict(h)
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertIn("### repository core", seen["diff"])
        self.assertIn("### repository client", seen["diff"])
        ev = json.loads((self.cfg.path("runs") / "t2" / "evidence.json").read_text())
        self.assertEqual(sorted(ev["facts"]["sha"]), ["client", "core"])
        self.assertEqual(ad.tested[0], [Module("c1", "addons/sub/c1", "client"), Module("m1", "m1", "core")])
        r1 = self.cfg.path("runs") / "t2" / "r1"
        self.assertTrue((r1 / "diff-core.patch").read_text())
        self.assertTrue((r1 / "diff-client.patch").read_text())

    def test_two_repositories_one_untouched(self):
        bases = self.two_repo_task()

        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n", repo="core")
            else:
                self.assertEqual(heads_of(h)["client"], bases["client"])
                verdict(h)
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)

    def test_stale_commit_of_one_repository_hands_back(self):
        bases = self.two_repo_task()

        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n", repo="core")
                commit(h, "addons/sub/c1/models/y.py", "y = 1\n", repo="client")
            else:
                verdict(h, commits={**heads_of(h), "client": bases["client"]})
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("did not review", ad.tracker.notes[-1])

    def test_nested_module_without_core_changes(self):
        src = self.tmp / "src-nested"
        base = make_repo(src, "a/b/mod")
        origin = self.tmp / "nested.git"
        sh("git", "clone", "-q", "--bare", str(src), str(origin))
        self.task = Task(id="t3", title="Nested", spec=self.task.spec, origin=origin, base=base,
                         meta={"replay": True})

        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "a/b/mod/models/x.py", "x = 1\n")
            else:
                verdict(h)
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertEqual(ad.tested[0], [Module("mod", "a/b/mod", "repo")])
        guard = json.loads((self.cfg.path("runs") / "t3" / "r1" / "guard" / "guard.json").read_text())
        self.assertEqual(guard["modules"], [{"name": "mod", "path": "a/b/mod", "repo": "repo"}])

    def test_nested_module_migration_still_stops(self):
        src = self.tmp / "src-nested"
        base = make_repo(src, "a/b/mod")
        origin = self.tmp / "nested.git"
        sh("git", "clone", "-q", "--bare", str(src), str(origin))
        self.task = Task(id="t4", title="Nested", spec=self.task.spec, origin=origin, base=base,
                         meta={"replay": True})

        def agent(stage, h, prompt):
            commit(h, "a/b/mod/migrations/19.0.1.1/pre-migrate.py", "def migrate(cr, v):\n    pass\n")
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("migration", ad.tracker.notes[-1])

    def test_rerun_after_handback_starts_clean(self):
        n = {"i": 0}

        def first(stage, h, prompt):   # pushed, then handed back on holdouts
            if stage == "implement":
                n["i"] += 1
                commit(h, "m1/models/x.py", f"x = {n['i']}\n")
            else:
                verdict(h)
            return session_result()

        result, _, _ = self.run_with(first, holdouts_ok=False)
        self.assertEqual(result, "handed_back")
        last = max(int(p.name[1:]) for p in (self.cfg.path("runs") / "t1").glob("r[0-9]*"))
        seen = {}

        def idle(stage, h, prompt):
            seen["head"] = sh("git", "rev-parse", "HEAD", cwd=h.repo).strip()
            return session_result()

        result, ad, ws = self.run_with(idle)
        self.assertEqual(result, "handed_back")
        self.assertIn("no commits", ad.tracker.notes[-1])     # the old commit is not new work
        self.assertEqual(seen["head"], self.task.base)        # the agent starts at base
        self.assertEqual(ws.started, [f"t1-r{last + 1}-implement"])   # numbering continues
        runs = self.cfg.path("runs") / "t1"
        self.assertTrue((runs / "r1" / "implement" / "cost.json").exists())   # first run's proof kept
        self.assertTrue((runs / "r1" / "holdout" / "holdouts.json").exists())

    def test_failed_holdouts_cost_no_review(self):
        """Course 3.2/4.1: the exact check runs before any paid review session."""
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", f"x = {len(h.repos)}{prompt.count('Acceptance')}\n")
            else:
                verdict(h)
            return session_result()

        result, ad, ws = self.run_with(agent, holdouts_ok=False)
        self.assertEqual(result, "handed_back")
        self.assertFalse([r for r in ws.started if "review" in r], ws.started)

    def test_guard_stops_migration(self):
        def agent(stage, h, prompt):
            commit(h, "m1/migrations/19.0.1.1/pre-migrate.py", "def migrate(cr, v):\n    pass\n")
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("migration", ad.tracker.notes[-1])

    def test_guard_stops_skipped_test(self):
        def agent(stage, h, prompt):
            commit(h, "m1/tests/test_m1.py", "import unittest\n@unittest.skip('x')\ndef test_one():\n    pass\n")
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("test_skipped", ad.tracker.notes[-1])

    def test_manifest_depends_change_stops(self):
        def agent(stage, h, prompt):
            commit(h, "m1/__manifest__.py", "{'name': 'M1', 'depends': ['stock', 'mrp']}\n")
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("manifest_depends", ad.tracker.notes[-1])

    def test_private_term_in_commit_message_stops_and_is_not_repeated(self):
        def agent(stage, h, prompt):
            commit(h, "m1/models/x.py", "x = 1\n", msg="[IMP] m1: same as in the Acme-Corp design")
            return session_result()

        result, ad, ws = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        note = ad.tracker.notes[-1]
        self.assertIn("private_terms: repo: commit messages (pattern not shown)", note)
        self.assertNotIn("acme", note.lower())
        self.assertFalse([r for r in ws.started if "test" in r or "review" in r])
        guard = (self.cfg.path("runs") / "t1" / "r1" / "guard" / "guard.json").read_text()
        self.assertNotIn("acme", guard.lower())

    def test_manifest_external_dependency_stops(self):
        for path, text in [
            ("m1/__manifest__.py", "{'name': 'M1', 'depends': ['stock'], "
                                   "'external_dependencies': {'python': ['requests']}}\n"),
            ("m9/__manifest__.py", "{'name': 'M9', 'depends': ['base'], "
                                   "'external_dependencies': {'python': ['lxml_html_clean']}}\n")]:
            shutil.rmtree(self.cfg.path("runs"), ignore_errors=True)

            def agent(stage, h, prompt, path=path, text=text):
                commit(h, path, text)
                return session_result()

            result, ad, _ = self.run_with(agent)
            self.assertEqual(result, "handed_back", path)
            self.assertIn("manifest_external_dependencies", ad.tracker.notes[-1])

    def test_policy_exception_lets_sudo_through_and_is_recorded(self):
        prompts = {}

        def agent(stage, h, prompt):
            prompts.setdefault(stage, prompt)
            if stage == "implement":
                commit(h, "m1/models/x.py", "recs = self.sudo().search([])\n")
            else:
                verdict(h)
            return session_result()

        self.task.exceptions = [{"rule": "sudo_or_sql", "repo": "repo", "paths": ["m1/models/x.py"],
                                 "reason": "superuser needed", "approved_by": "A Person",
                                 "expires": "2999-12-31"}]
        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertIn("`sudo_or_sql` is lifted in m1/models/x.py", prompts["implement"])
        self.assertIn("`sudo_or_sql` is lifted in m1/models/x.py", prompts["review"])
        ev = json.loads((self.cfg.path("runs") / "t1" / "evidence.json").read_text())
        self.assertEqual(ev["exceptions"][0]["approved_by"], "A Person")
        self.assertEqual(len(ev["guard_waived"]), 1)

    def test_expired_policy_exception_never_starts(self):
        self.task.exceptions = [{"rule": "sudo_or_sql", "repo": "repo", "paths": ["m1/models/x.py"],
                                 "reason": "r", "approved_by": "A Person", "expires": "2000-01-01"}]
        result, ad, ws = self.run_with(lambda *a: session_result())
        self.assertEqual(result, "handed_back")
        self.assertIn("policy exceptions: exception 1: expired", ad.tracker.notes[-1])
        self.assertEqual(ws.started, [])

    def test_sudo_without_exception_still_stops(self):
        def agent(stage, h, prompt):
            commit(h, "m1/models/x.py", "recs = self.sudo().search([])\n")
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("sudo_or_sql", ad.tracker.notes[-1])

    def test_sessions_do_not_see_the_tracker_id_or_title(self):
        """A candidate's tracker title may say "known defect"; reviewers must not read it."""
        prompts = []

        def agent(stage, h, prompt):
            prompts.append(prompt)
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                verdict(h)
            return session_result()

        self.task.title = "candidate with a known defect: off by one"
        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "review", ad.tracker.notes)
        for p in prompts:
            self.assertIn("Task: Task\n", p)           # the spec's own heading
            self.assertNotIn("known defect", p)
            self.assertNotIn("t1", p.split("---")[0])

    def test_review_finding_then_fix(self):
        rounds = {"implement": 0}

        def agent(stage, h, prompt):
            if stage == "implement":
                rounds["implement"] += 1
                if rounds["implement"] == 2:
                    self.assertIn("Review findings", (h.task_dir / "feedback.md").read_text())
                commit(h, "m1/models/x.py", f"x = {rounds['implement']}\n")
            elif stage == "review":
                x = (h.repo / "m1/models/x.py").read_text()
                bad = [{"severity": "important", "file": "m1/models/x.py", "line": 1,
                        "criterion": "AC-1", "summary": "x must be 2", "verified": True}]
                verdict(h, [] if "2" in x else bad)
            return session_result()

        result, _, _ = self.run_with(agent)
        self.assertEqual(result, "review")
        self.assertEqual(rounds["implement"], 2)

    def test_handback_question(self):
        def agent(stage, h, prompt):
            (h.out_dir / "handback.md").write_text("AC-1 and AC-2 contradict: which wins?")
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertIn("contradict", ad.tracker.notes[-1])

    def test_holdouts_failing_never_ready(self):
        n = {"i": 0}

        def agent(stage, h, prompt):
            if stage == "implement":
                n["i"] += 1
                if n["i"] > 1:
                    feedback = (h.task_dir / "feedback.md").read_text()
                    self.assertIn("m1:TestHidden.test_ac1", feedback)
                    self.assertNotIn("class TestHidden", feedback)
                commit(h, "m1/models/x.py", f"x = {n['i']}\n")
            else:
                verdict(h)
            return session_result()

        result, ad, _ = self.run_with(agent, holdouts_ok=False)
        self.assertEqual(result, "handed_back")
        self.assertNotIn("Review", ad.tracker.states)
        self.assertIn("holdouts", ad.tracker.notes[-1])

    def test_no_holdouts_never_starts(self):
        result, ad, ws = self.run_with(lambda *a: session_result(), holdouts=False)
        self.assertEqual(result, "handed_back")
        self.assertIn("no hidden tests", ad.tracker.notes[-1])
        self.assertEqual(ws.started, [])

    def test_untrusted_holdout_run_hands_back_at_once(self):
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                verdict(h)
            return session_result()

        ws = FakeWorkspace(self.tmp / "ws", agent)
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir()
        ad = FakeOdooAdapter(self.cfg, ws)
        ad.run_holdouts = lambda *a: {"holdout-run": False}
        result = Dispatcher(self.cfg, ad).run_task(self.task)
        self.assertEqual(result, "handed_back")
        self.assertIn("no trusted result", ad.tracker.notes[-1])
        self.assertEqual(len([r for r in ws.started if "implement" in r]), 1)   # no extra rounds

    def test_symlinked_handback_is_not_read(self):
        secret = self.tmp / "host-secret.txt"
        secret.write_text("TOKEN-123")

        def agent(stage, h, prompt):
            (h.out_dir / "handback.md").symlink_to(secret)
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertEqual(result, "handed_back")
        self.assertNotIn("TOKEN-123", "".join(ad.tracker.notes))
        self.assertIn("handback refused", ad.tracker.notes[-1])
        events = (self.cfg.path("runs") / "t1" / "events.jsonl").read_text()
        self.assertNotIn("TOKEN-123", events)

    def test_factory_error_hands_back_instead_of_hanging(self):
        def agent(stage, h, prompt):
            commit(h, "m1/models/x.py", "x = 1\n")
            return session_result()

        ws = FakeWorkspace(self.tmp / "ws", agent)
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir()
        ad = FakeOdooAdapter(self.cfg, ws)

        def boom(*a, **k):
            raise RuntimeError("compose up failed: no space left")
        ad.lint = boom
        result = Dispatcher(self.cfg, ad).run_task(self.task)
        self.assertEqual(result, "handed_back")
        self.assertIn("factory error: RuntimeError", ad.tracker.notes[-1])
        self.assertEqual(ad.tracker.states[-1], "Handed back")

    def test_stop_mid_task_requeues(self):
        flag = self.cfg.path("stop_flag")

        def agent(stage, h, prompt):
            commit(h, "m1/models/x.py", "x = 1\n")
            flag.write_text("maintenance")      # set while the task runs
            return session_result()

        result, ad, _ = self.run_with(agent)
        self.assertTrue(result.startswith("stopped"))
        self.assertEqual(ad.tracker.states[-1], "Confirmed")

    def test_stop_flag(self):
        (self.cfg.path("stop_flag")).write_text("maintenance")
        result, ad, ws = self.run_with(lambda *a: session_result())
        self.assertTrue(result.startswith("stopped"))
        self.assertEqual(ws.started, [])

    def test_no_commits(self):
        result, ad, _ = self.run_with(lambda stage, h, p: session_result())
        self.assertEqual(result, "handed_back")
        self.assertIn("no commits", ad.tracker.notes[-1])


if __name__ == "__main__":
    unittest.main()


class FixedCandidateTest(Base):
    """meta.candidate: no implement session, no fix rounds, every failure is REJECTED."""

    def candidate(self, text="x = 1\n"):
        src = self.tmp / "src"
        sh("git", "checkout", "-q", "-B", "cand", self.task.base, cwd=src)
        (src / "m1" / "models" / "x.py").write_text(text)
        sh("git", "add", "-A", cwd=src)
        sh("git", "commit", "-q", "-m", "[IMP] m1: x", cwd=src)
        sha = sh("git", "rev-parse", "HEAD", cwd=src).strip()
        sh("git", "push", "-q", str(self.task.origin), "cand", cwd=src)
        self.task.meta = {"local": True, "candidate": {"repo": sha}}
        return sha

    @staticmethod
    def reviewer(findings=()):
        def agent(stage, h, prompt):
            if stage == "implement":
                raise AssertionError("no implement session for a fixed candidate")
            verdict(h, findings)
            return session_result()
        return agent

    def test_good_candidate_is_ready_without_implement(self):
        sha = self.candidate()
        result, ad, ws = self.run_with(self.reviewer())
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertFalse([r for r in ws.started if "implement" in r])
        ev = json.loads((self.cfg.path("runs") / "t1" / "evidence.json").read_text())
        self.assertEqual(ev["facts"]["sha"], {"repo": sha})
        self.assertTrue(ev["decision"]["ready"])

    def test_known_defect_is_rejected_by_hidden_tests(self):
        self.candidate()
        result, ad, ws = self.run_with(self.reviewer(), holdouts_ok=False)
        self.assertEqual(result, "handed_back")
        self.assertIn("REJECTED (fixed candidate): hidden tests failed: m1:TestHidden.test_ac1",
                      ad.tracker.notes[-1])
        self.assertEqual(len([r for r in ws.started if "holdout" in r]), 1)   # no second round
        rej = json.loads((self.cfg.path("runs") / "t1" / "rejected.json").read_text())
        self.assertEqual(rej["verdict"], "REJECTED")

    def test_review_finding_and_hidden_tests_both_recorded(self):
        self.candidate()
        bad = [{"severity": "important", "file": "m1/models/x.py", "line": 1,
                "summary": "wrong split", "verified": True}]
        result, ad, ws = self.run_with(self.reviewer(bad), holdouts_ok=False)
        note = ad.tracker.notes[-1]
        self.assertIn("review findings", note)
        self.assertIn("hidden tests failed", note)
        self.assertEqual(len([r for r in ws.started if "holdout" in r]), 1)

    def test_failed_module_tests_reject_without_triage(self):
        self.candidate()
        ws_agent = self.reviewer()
        ws = FakeWorkspace(self.tmp / "ws", ws_agent)
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir()
        ad = FakeOdooAdapter(self.cfg, ws)
        ad.tests_pass = False
        result = Dispatcher(self.cfg, ad).run_task(self.task)
        self.assertEqual(result, "handed_back")
        self.assertIn("REJECTED (fixed candidate): # Module tests failed", ad.tracker.notes[-1])
        self.assertFalse([r for r in ws.started if "triage" in r or "review" in r])

    def test_unknown_or_short_sha_is_handed_back(self):
        self.candidate()
        for sha, msg in [("0" * 40, "not found in origin"), ("abc123", "need a full sha")]:
            self.task.meta = {"local": True, "candidate": {"repo": sha}}
            shutil.rmtree(self.cfg.path("runs"), ignore_errors=True)
            result, ad, _ = self.run_with(self.reviewer())
            self.assertEqual(result, "handed_back")
            self.assertIn(msg, ad.tracker.notes[-1])


class ReviewQueueTest(Base):
    """Checklist 8.1: a full review queue stops new work until a person decides."""

    def ready(self, tid):
        d = self.cfg.path("runs") / tid
        d.mkdir(parents=True, exist_ok=True)
        (d / "state.json").write_text(json.dumps({"state": "review", "shas": {"repo": "a" * 40}}))

    def agent(self, stage, h, prompt):
        if stage == "implement":
            commit(h, "m1/models/x.py", "x = 1\n")
        else:
            verdict(h)
        return session_result()

    def test_full_queue_waits_and_a_decision_frees_a_place(self):
        for t in ("q1", "q2", "q3"):
            self.ready(t)
        result, ad, ws = self.run_with(self.agent)
        self.assertTrue(result.startswith("waiting: review queue full (3/3"), result)
        self.assertEqual(ws.started, [])
        self.assertNotIn("In Progress", ad.tracker.states)      # not claimed, not handed back
        d = Dispatcher(self.cfg, ad)
        out = d.decide("q2", True, "A Person", "looks right")
        self.assertEqual(out["shas"], {"repo": "a" * 40})
        self.assertEqual(d.review_queue(), ["q1", "q3"])
        result, _, _ = self.run_with(self.agent)
        self.assertEqual(result, "review")

    def test_decide_only_once_and_only_on_a_ready_task(self):
        self.ready("q1")
        ad = FakeOdooAdapter(self.cfg, FakeWorkspace(self.tmp / "w", self.agent))
        d = Dispatcher(self.cfg, ad)
        d.decide("q1", False, "A Person", "wrong direction")
        with self.assertRaises(ValueError):
            d.decide("q1", True, "Someone Else")               # a decision is never overwritten
        (self.cfg.path("runs") / "q9").mkdir()
        (self.cfg.path("runs") / "q9" / "state.json").write_text('{"state": "handed_back"}')
        with self.assertRaises(ValueError):
            d.decide("q9", True, "A Person")
        with self.assertRaises(ValueError):
            self.ready("q8") or d.decide("q8", True, " ")


class StartFromCandidateTest(Base):
    """meta.start: round 1 is a given change, later rounds are the agent fixing it."""

    def test_agent_fixes_a_defective_start_after_hidden_test_feedback(self):
        src = self.tmp / "src"
        sh("git", "checkout", "-q", "-B", "cand", self.task.base, cwd=src)
        (src / "m1" / "models" / "x.py").write_text("x = 'wrong'\n")
        sh("git", "add", "-A", cwd=src)
        sh("git", "commit", "-q", "-m", "[IMP] m1: x", cwd=src)
        sha = sh("git", "rev-parse", "HEAD", cwd=src).strip()
        sh("git", "push", "-q", str(self.task.origin), "cand", cwd=src)
        self.task.meta = {"local": True, "start": {"repo": sha}}
        feedbacks, starts = [], []

        def agent(stage, h, prompt):
            if stage == "implement":
                starts.append(sh("git", "rev-parse", "HEAD", cwd=h.repo).strip())
                fb = h.task_dir / "feedback.md"
                feedbacks.append(fb.read_text() if fb.exists() else "")
                commit(h, "m1/models/x.py", "x = 'right'\n", msg="[FIX] m1: x")
            else:
                verdict(h)
            return session_result()

        def hidden_ok(h):
            return (h.repo / "m1" / "models" / "x.py").read_text() == "x = 'right'\n"

        result, ad, ws = self.run_with(agent, holdouts_ok=hidden_ok)
        self.assertEqual(result, "review", ad.tracker.notes)
        self.assertEqual(starts, [sha])                       # the agent starts from the given change
        self.assertIn("m1:TestHidden.test_ac1", feedbacks[0])  # and learns only the failed test id
        self.assertNotIn("wrong", feedbacks[0])
        self.assertEqual([r for r in ws.started if "implement" in r], ["t1-r2-implement"])
