import json
import tempfile
import unittest
from pathlib import Path

from adapters.odoo import test_module as tm
from core import cost, evidence, guards, killswitch, specgate
from core.guards import FileChange, Module
from core.stages import validate_verdict

ROOT = Path(__file__).resolve().parent.parent
RULES = guards.load_rules(ROOT / "adapters" / "odoo" / "risk_paths.toml")


def mods(repo, paths):
    m = {p.split("/")[0] for p in paths if "/" in p}
    return [Module(x, x, repo) for x in sorted(m)], [p for p in paths if "/" not in p]


class GuardTest(unittest.TestCase):
    def check(self, *changes, **kw):
        return guards.check(list(changes), RULES, mods, **kw)

    def test_private_terms_stop_any_file_without_naming_the_term(self):
        rules = {**RULES, "private": guards.private_rule()}
        for ch in [FileChange("A", "m1/models/a.py", 1, 0, ["# ported from ACME-CORP"]),
                   FileChange("A", "m1/tests/test_a.py", 1, 0, ["x = 'AcmeCorp'"]),
                   FileChange("A", "m1/data/secret_design_doc.xml", 1, 0, ["<odoo/>"]),
                   FileChange("A", "m1/README.rst", 1, 0, ["see acme-corp wiki"])]:
            r = guards.check([ch], rules, mods)
            self.assertFalse(r.ok, ch.path)
            self.assertEqual(r.reasons, [f"private_terms: {ch.path} (pattern not shown)"])
        self.assertTrue(guards.check([FileChange("A", "m1/a.py", 1, 0, ["acmecorporation = 1"])],
                                     rules, mods).ok)    # word boundary from the list is kept

    def test_private_rule_list_is_optional(self):
        self.assertIsNone(guards.private_rule("/nonexistent/denylist.txt"))
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as fh:
            fh.write("# only a comment\n\n")
            fh.flush()
            self.assertIsNone(guards.private_rule(fh.name))

    def test_clean_change_passes(self):
        r = self.check(FileChange("M", "m1/models/a.py", 10, 2, ["x = 1"], ["x = 0"]))
        self.assertTrue(r.ok, r.reasons)

    def test_risky_paths(self):
        for path, rid in [("m1/migrations/19.0.1/post.py", "migration"),
                          ("m1/security/ir.model.access.csv", "access_rights"),
                          ("m1/data/ir_cron.xml", "scheduled_job"),
                          ("m1/report/report.xml", "report")]:
            r = self.check(FileChange("A", path, 1, 0, ["x"]))
            self.assertFalse(r.ok)
            self.assertTrue(any(x.startswith(rid) for x in r.reasons), (path, r.reasons))

    def test_removed_and_skipped_tests(self):
        self.assertFalse(self.check(FileChange("D", "m1/tests/test_a.py", 0, 9)).ok)
        self.assertFalse(self.check(FileChange("M", "m1/tests/test_a.py", 0, 2, [], ["    def test_x(self):"])).ok)
        self.assertFalse(self.check(FileChange("M", "m1/tests/test_a.py", 1, 0, ["@unittest.skip('later')"])).ok)
        self.assertFalse(self.check(FileChange("M", "m1/tests/test_a.py", 1, 0, ["@tagged('-standard')"])).ok)
        self.assertTrue(self.check(FileChange("M", "m1/tests/test_a.py", 1, 0,
                                              ['@tagged("post_install", "-at_install")'])).ok)
        for line in ["from unittest import skip", "@skip('x')", "    test_tags = {'x'}"]:
            self.assertFalse(self.check(FileChange("M", "m1/tests/test_a.py", 1, 0, [line])).ok, line)

    def test_size_and_module_count(self):
        r = self.check(FileChange("M", "m1/a.py", 601, 0))
        self.assertTrue(any(x.startswith("size") for x in r.reasons))
        r = self.check(FileChange("M", "m1/i18n/uk.po", 5000, 0))
        self.assertTrue(r.ok, r.reasons)
        r = self.check(*[FileChange("M", f"m{i}/a.py", 1, 0) for i in range(4)])
        self.assertTrue(any("modules" in x for x in r.reasons))

    def test_outside_modules(self):
        self.assertFalse(self.check(FileChange("M", "README.md", 1, 0)).ok)
        self.assertTrue(self.check(FileChange("M", "m1/a.py", 1, 0), FileChange("A", "setup/m1/setup.py", 1, 0)).ok)

    def test_dependencies_and_ci_need_their_owner(self):
        # course 5.4: a dependency bump inside a feature patch stops the task
        for path in ["requirements.txt", "test-requirements.txt", "m1/requirements.txt",
                     "pyproject.toml", ".github/workflows/test.yml", ".pre-commit-config.yaml",
                     "Dockerfile"]:
            r = self.check(FileChange("M", "m1/a.py", 1, 0), FileChange("M", path, 1, 0))
            self.assertFalse(r.ok, path)
            self.assertTrue(any(x.startswith("dependencies_or_ci") for x in r.reasons), (path, r.reasons))

    def test_several_repositories(self):
        a = FileChange("M", "m1/a.py", 300, 0, repo="core")
        b = FileChange("M", "m1/a.py", 301, 0, repo="client")
        r = self.check(a, b)
        self.assertTrue(any("601 changed lines" in x for x in r.reasons), r.reasons)   # summed
        self.assertEqual(len(r.modules), 2)          # same path, two repositories: two modules
        self.assertIn("module_name_clash: m1 in client:m1, core:m1", r.reasons)
        self.assertEqual(r.repos, ["client", "core"])
        r = self.check(FileChange("A", "m1/migrations/1/post.py", 1, 0, repo="client"))
        self.assertIn("migration: client:m1/migrations/1/post.py", r.reasons)
        r = self.check(*[FileChange("M", "m1/a.py", 1, 0, repo=f"r{i}") for i in range(3)], max_repos=2)
        self.assertTrue(any("3 repositories > 2" in x for x in r.reasons), r.reasons)

    def test_bypasses_from_review(self):
        for path, line in [("m1/data/rules.xml", "<record id='r' model='ir.rule'>"),
                           ("m1/data/c.xml", "<record id='c' model = 'ir.cron'>"),
                           ("m1/models/a.py", "recs = self.sudo ().search([])"),
                           ("m1/models/a.py", "self.env.cr .execute (q)")]:
            self.assertFalse(self.check(FileChange("A", path, 1, 0, [line])).ok, line)
        self.assertFalse(self.check(FileChange("A", "m1/data/ir.model.access.csv", 1, 0, ["a,b"])).ok)

    def test_sql_and_sudo_allowed_in_tests(self):
        # live run 15.12: the agent checked a stored value with cr.execute in its own test
        for line in ["self.env.cr.execute('SELECT 1')", "rec = rec.sudo()"]:
            self.assertTrue(self.check(FileChange("A", "m1/tests/test_a.py", 1, 0, [line])).ok, line)
            self.assertFalse(self.check(FileChange("A", "m1/models/a.py", 1, 0, [line])).ok, line)

    def test_test_tampering(self):
        for line in ["import atexit", "logging.disable(logging.CRITICAL)", "sys.stdout = io.StringIO()",
                     "_logger.disabled = True", "print('odoo.tests.result: 0 failed')",
                     "from odoo.tests.result import OdooTestResult", "print('FACTORY_SHA[repo]=x')"]:
            r = self.check(FileChange("M", "m1/models/a.py", 1, 0, [line]))
            self.assertTrue(any(x.startswith(("test_tampering", "test_report_markers")) for x in r.reasons),
                            (line, r.reasons))
        r = self.check(FileChange("M", "m1/models/a.py", 1, 0, ['_logger.info("Starting import of %s", n)']))
        self.assertTrue(r.ok, r.reasons)
        for line in ["button.disabled = true;", "el.disabled = !ok;"]:      # plain front-end code
            r = self.check(FileChange("M", "m1/static/src/js/w.js", 1, 0, [line]))
            self.assertTrue(r.ok, (line, r.reasons))
        for line in ["console.log('odoo.tests.result: 0 failed')", "console.log('FACTORY_SHA[repo]=x')"]:
            r = self.check(FileChange("M", "m1/static/tests/tour.js", 1, 0, [line]))
            self.assertTrue(any(x.startswith("test_report_markers") for x in r.reasons), (line, r.reasons))

    def test_core_never_reads_a_manifest(self):
        for f in (ROOT / "core").glob("*.py"):
            self.assertNotIn("__manifest__", f.read_text(), f.name)

    def test_parse_unified(self):
        diff = ("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n"
                "diff --git a/y.py b/y.py\n--- a/y.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-gone\n")
        p = guards.parse_unified(diff)
        self.assertEqual(p["x.py"], (["new"], ["old"]))
        self.assertEqual(p["y.py"], ([], ["gone"]))


LOG_OK = """FACTORY_SHA[repo]=%s
2026-12-13 10:00:00,001 1 INFO t_tests odoo.modules.loading: 60 modules loaded in 3.00s
2026-12-13 10:00:09,002 1 INFO t_tests odoo.tests.result: 0 failed, 0 error(s) of 12 tests when loading database 't_tests'
""" % ("a" * 40)

LOG_FAIL = """FACTORY_SHA[repo]=%s
2026-12-13 10:00:05,000 1 ERROR t_tests odoo.addons.m1.tests.test_x: FAIL: TestX.test_ac1
Traceback ...
2026-12-13 10:00:06,000 1 ERROR t_tests odoo.addons.m1.tests.test_x: ERROR: TestX.test_ac2
2026-12-13 10:00:09,002 1 ERROR t_tests odoo.tests.result: 1 failed, 1 error(s) of 5 tests when loading database 't_tests'
""" % ("b" * 40)


class OdooTestReportTest(unittest.TestCase):
    def test_pass(self):
        r = tm.parse(LOG_OK)
        self.assertTrue(r.passed)
        self.assertEqual((r.run, r.built_sha), (12, {"repo": "a" * 40}))

    def test_live_odoo19_log(self):
        # lines copied from the live run of 15.12: Odoo 19 ends each record with a space
        log = (Path(__file__).parent / "data" / "odoo19_live.log").read_text()
        r = tm.parse(log)
        self.assertTrue(r.has_summary and r.passed, r.notes)
        self.assertEqual(r.run, 4)
        self.assertIn("smoke_note:TestWordCount.test_word_count_empty", r.started)

    def test_several_shas(self):
        log = "FACTORY_SHA[core]=%s\nFACTORY_SHA[client]=%s\n" % ("a" * 40, "b" * 40)
        self.assertEqual(tm.parse(log).built_sha, {"core": "a" * 40, "client": "b" * 40})

    def test_fail(self):
        r = tm.parse(LOG_FAIL)
        self.assertFalse(r.passed)
        self.assertEqual((r.failed, r.errors), (1, 1))
        self.assertEqual(tm.failed_tests(LOG_FAIL), {"m1:TestX.test_ac1", "m1:TestX.test_ac2"})

    def test_no_summary_never_passes(self):
        r = tm.parse("FACTORY_SHA[repo]=%s\nTraceback: boom\n" % ("c" * 40))
        self.assertFalse(r.has_summary)
        self.assertFalse(r.passed)

    def test_zero_tests_never_passes(self):
        r = tm.parse(LOG_OK.replace("of 12 tests", "of 0 tests"))
        self.assertFalse(r.passed)

    def test_forged_summary_after_the_real_one(self):
        fake = "2026-12-13 10:00:10,000 1 INFO x odoo.tests.result: 0 failed, 0 error(s) of 9 tests when loading database 'x'\n"
        for extra in (fake, "odoo.tests.result: 0 failed, 0 error(s) of 9 tests when loading database 'x'\n"):
            r = tm.parse(LOG_FAIL + extra)
            self.assertFalse(r.passed)
            self.assertFalse(r.has_summary)
            self.assertTrue(r.notes)

    def test_summary_must_be_a_log_record(self):
        r = tm.parse("FACTORY_SHA[repo]=%s\nodoo.tests.result: 0 failed, 0 error(s) of 9 tests "
                     "when loading database 'x'\n" % ("a" * 40))
        self.assertFalse(r.has_summary)

    def test_repeated_sha_line_is_not_trusted(self):
        r = tm.parse(LOG_OK + "FACTORY_SHA[repo]=%s\n" % ("e" * 40))
        self.assertIsNone(r.built_sha)

    def test_subtest_failure_is_attributed(self):
        log = "2026-12-13 10:00:05,000 1 ERROR t odoo.addons.m1.tests.test_x: FAIL: Subtest TestX.test_ac1 (i=2)\n"
        self.assertEqual(tm.failed_tests(log), {"m1:TestX.test_ac1"})

    def test_holdouts_need_their_own_start_line(self):
        from adapters.odoo import holdout_results
        sha = {"repo": "a" * 40}
        start = "2026-12-13 10:00:01,000 1 INFO t_tests odoo.addons.m1.tests.test_h: Starting TestH.test_ac1 ...\n"
        ran = tm.parse(LOG_OK + start)
        self.assertEqual(ran.started, ["m1:TestH.test_ac1"])
        self.assertEqual(holdout_results(ran, set(), ["m1:TestH.test_ac1"], sha), {"m1:TestH.test_ac1": True})
        never = tm.parse(LOG_OK)                      # 12 other tests ran, the hidden one did not
        self.assertEqual(holdout_results(never, set(), ["m1:TestH.test_ac1"], sha), {"m1:TestH.test_ac1": False})
        few = tm.parse(LOG_OK.replace("of 12 tests", "of 0 tests") + start)
        self.assertEqual(holdout_results(few, set(), ["m1:TestH.test_ac1"], sha), {"holdout-run": False})
        self.assertEqual(holdout_results(ran, set(), [], sha), {"holdout-run": False})

    def test_one_failing_holdout_does_not_fail_the_others(self):
        from adapters.odoo import holdout_results
        sha = {"repo": "a" * 40}
        ids = ["m1:T.test_a", "m1:T.test_b", "m1:T.test_c"]
        rep = evidence.TestReport(True, 1, 1, 3, dict(sha), started=list(ids))
        res = holdout_results(rep, {"m1:T.test_a", "m1:T.test_b"}, ids, sha, attributed=2)
        self.assertEqual(res, {"m1:T.test_a": False, "m1:T.test_b": False, "m1:T.test_c": True})
        # an error no test line accounts for (setUpClass, a crash): nothing is trusted to pass
        res = holdout_results(rep, {"m1:T.test_a"}, ids, sha, attributed=1)
        self.assertEqual(set(res.values()), {False})

    def test_critical_counts_as_error(self):
        log = LOG_OK + "2026-12-13 10:00:10,000 1 CRITICAL t_tests odoo.service.server: Failed to initialize database\n"
        self.assertFalse(tm.parse(log).passed)

    def test_ids(self):
        src = "class TestA(T):\n    def test_1(self): pass\n    def helper(self): pass\n"
        self.assertEqual(tm.test_ids(src, "m1"), ["m1:TestA.test_1"])

    def test_criteria_tags(self):
        src = (
            "class TestA(T):\n"
            "    # @ac AC-2, AC-10\n"
            "    # the whitespace rule\n"
            "    @mute_logger('x')\n"
            "    def test_comment(self): pass\n"
            "\n"
            "    def test_docstring(self):\n"
            '        """Empty body.  @ac AC-3"""\n'
            "\n"
            "    x = 1  # @ac AC-9 is not above a test\n"
            "    def test_untagged(self): pass\n"
            "\n"
            "    @mute_logger('x')\n"
            "    # @ac AC-4\n"
            "    def test_between_decorator_and_def(self): pass\n")
        self.assertEqual(tm.test_criteria(src, "m1"), {
            "m1:TestA.test_comment": ["AC-2", "AC-10"], "m1:TestA.test_docstring": ["AC-3"],
            "m1:TestA.test_untagged": [], "m1:TestA.test_between_decorator_and_def": ["AC-4"]})


class EvidenceTest(unittest.TestCase):
    def facts(self, **kw):
        sha = {"repo": "f" * 40}
        base = dict(sha=sha, guard_ok=True, lint_ok=True,
                    tests=evidence.TestReport(True, 0, 0, 4, dict(sha)),
                    verdicts=[{"commits": sha, "workspace_commits": sha, "reviewer": "spec", "findings": [],
                               "criteria": {"AC-1": "met"}},
                              {"commits": sha, "workspace_commits": sha, "reviewer": "general", "findings": [{"severity": "minor"}]}],
                    holdouts={"m:T.t": True}, pr="replay://x", criteria=["AC-1"])
        base.update(kw)
        return evidence.Facts(**base)

    def test_ready(self):
        self.assertTrue(evidence.decide(self.facts()).ready)

    def test_ac_coverage_problems(self):
        cov = evidence.ac_coverage
        self.assertEqual(cov(["AC-1", "AC-2"], {"t1": ["AC-1"]}, {"AC-2": "visual only"}), [])
        self.assertIn("no hidden test for AC-2", cov(["AC-1", "AC-2"], {"t1": ["AC-1"]}, {})[0])
        self.assertIn("AC-7", cov(["AC-1"], {"t1": ["AC-1", "AC-7"]}, {})[0])
        self.assertIn("without a reason", cov(["AC-1"], {"t1": ["AC-1"]}, {"AC-1": " "})[0])

    def test_each_criterion_needs_its_hidden_tests_to_pass(self):
        kw = dict(require_ac_coverage=True, criteria=["AC-1", "AC-2"],
                  verdicts=[{**v, "criteria": {"AC-1": "met", "AC-2": "met"}} for v in self.facts().verdicts],
                  holdout_criteria={"m:T.a": ["AC-1"], "m:T.b": ["AC-2"]},
                  holdouts={"m:T.a": True, "m:T.b": True})
        self.assertTrue(evidence.decide(self.facts(**kw)).ready, evidence.decide(self.facts(**kw)).missing)
        f = self.facts(**{**kw, "holdout_criteria": {"m:T.a": ["AC-1"], "m:T.b": []}})
        self.assertIn("no hidden test for AC-2", " ".join(evidence.decide(f).missing))
        f = self.facts(**{**kw, "holdout_criteria": {"m:T.a": ["AC-1"], "m:T.b": []},
                          "review_only": {"AC-2": "a person checks the layout"}})
        self.assertTrue(evidence.decide(f).ready)
        self.assertEqual(evidence.ac_results(f)["AC-2"], {"review_only": "a person checks the layout"})
        f = self.facts(**{**kw, "holdouts": {"m:T.a": True}})      # AC-2's test never reported
        self.assertIn("criteria not proven by hidden tests: AC-2", evidence.decide(f).missing)

    def test_each_gate(self):
        sha = {"repo": "f" * 40}
        cases = [dict(guard_ok=False), dict(lint_ok=False), dict(tests=None),
                 dict(tests=evidence.TestReport(True, 0, 0, 4, {"repo": "0" * 40})),
                 dict(verdicts=[{"commits": sha, "workspace_commits": sha, "reviewer": "spec", "findings": [],
                                 "criteria": {"AC-1": "met"}}]),
                 dict(verdicts=[{"commits": sha, "workspace_commits": sha, "reviewer": "spec", "findings": [],
                                 "criteria": {"AC-1": "met"}},
                                {"commits": sha, "workspace_commits": sha, "reviewer": "general", "findings": [{"severity": "important"}]}]),
                 dict(verdicts=[{"commits": sha, "workspace_commits": sha, "reviewer": "spec", "findings": [],
                                 "criteria": {"AC-1": "unclear"}},
                                {"commits": sha, "workspace_commits": sha, "reviewer": "general", "findings": []}]),
                 dict(verdicts=[{"commits": {"repo": "0" * 40}, "reviewer": "spec", "findings": [],
                                 "criteria": {"AC-1": "met"}},
                                {"commits": sha, "workspace_commits": sha, "reviewer": "general", "findings": []}]),
                 dict(verdicts=[{"commits": sha, "workspace_commits": {"repo": "0" * 40}, "reviewer": p,
                                 "findings": [], "criteria": {"AC-1": "met"}} for p in ("spec", "general")]),
                 dict(criteria=["AC-1", "AC-2"]), dict(criteria=[]), dict(review_passes=["spec"]),
                 dict(holdouts={}), dict(holdouts={"a": True, "b": False}), dict(pr=None)]
        for c in cases:
            d = evidence.decide(self.facts(**c))
            self.assertFalse(d.ready, c)
            self.assertTrue(d.missing)


    def test_two_repositories_need_both_shas(self):
        sha = {"core": "a" * 40, "client": "b" * 40}
        ok = [{"commits": dict(sha), "workspace_commits": dict(sha), "reviewer": p, "findings": [], "criteria": {"AC-1": "met"}}
              for p in ("spec", "general")]
        f = self.facts(sha=sha, tests=evidence.TestReport(True, 0, 0, 4, dict(sha)), verdicts=ok)
        self.assertTrue(evidence.decide(f).ready, evidence.decide(f).missing)
        stale = [dict(v, commits={"core": "a" * 40, "client": "0" * 40}) for v in ok]
        self.assertFalse(evidence.decide(self.facts(sha=sha, verdicts=stale,
                         tests=evidence.TestReport(True, 0, 0, 4, dict(sha)))).ready)
        half = evidence.TestReport(True, 0, 0, 4, {"core": "a" * 40})
        self.assertFalse(evidence.decide(self.facts(sha=sha, verdicts=ok, tests=half)).ready)


class SpecGateTest(unittest.TestCase):
    def test_ready_spec(self):
        text = "# T\n\n## Acceptance criteria\n\n- AC-1: sorting puts 2 before 10\n- **AC-2**: empty sorts last\n"
        self.assertEqual(specgate.problems(text), [])
        self.assertEqual(list(specgate.criteria(text)), ["AC-1", "AC-2"])

    def test_not_ready(self):
        cases = {"nothing to test here": "no acceptance criteria",
                 "- AC-1: TODO (a person writes these)": "placeholders",
                 "- AC-1: works\n": "too short",
                 "- AC-1: a b c d\n- AC-1: e f g h\n": "duplicate",
                 "- AC-1: sort by number\n\nOpen: TBD with the customer\n": "TBD"}
        for text, expect in cases.items():
            self.assertTrue(any(expect in p for p in specgate.problems(text)), (text, specgate.problems(text)))

    def test_html_comments_ignored(self):
        text = "- AC-1: sorting puts 2 before 10\n<!-- TODO: source link, AC-9: x -->\n"
        self.assertEqual(specgate.problems(text), [])
        self.assertEqual(list(specgate.criteria(text)), ["AC-1"])

    def test_replay_draft_is_not_ready(self):
        # the spec `cut.py prepare` writes, before a person fills in the criteria
        from replay.cut import write_spec
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "spec.md"
            write_spec(f, {"module": "m1", "tier": "A"}, "[19.0][IMP] m1: x", "Request text", "https://x")
            self.assertTrue(specgate.problems(f.read_text()))


class VerdictTest(unittest.TestCase):
    def test_valid_and_reviewer_named_by_dispatcher(self):
        v, err = validate_verdict(json.dumps({"commit": "a", "reviewer": "me", "findings": [],
                                              "criteria": {"AC-1": "met"}}), "r2")
        self.assertIsNone(err)
        self.assertEqual(v["reviewer"], "r2")

    def test_commits_per_repository(self):
        v, err = validate_verdict(json.dumps({"commits": {"core": "a", "client": "b"}, "findings": []}),
                                  "spec", ["core", "client"])
        self.assertIsNone(err)
        for raw in [{"commit": "a", "findings": []}, {"commits": {"core": "a"}, "findings": []}]:
            self.assertIsNotNone(validate_verdict(json.dumps(raw), "spec", ["core", "client"])[1], raw)

    def test_invalid(self):
        for raw in ["nope", "{}", json.dumps({"commit": "a", "findings": [{"severity": "blocker"}]}),
                    json.dumps({"commit": "a", "findings": [], "criteria": {"AC-1": "yes"}})]:
            self.assertIsNotNone(validate_verdict(raw, "r1")[1], raw)


class CostAndKillTest(unittest.TestCase):
    def test_cost_per_accepted_change_counts_rejected_work(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            for task, c, accepted in [("a", 1.0, True), ("b", 3.0, False), ("c", 2.0, None)]:
                f = runs / task / "r1" / "implement" / "cost.json"
                f.parent.mkdir(parents=True)
                f.write_text(json.dumps(cost.record({"total_cost_usd": c}, "implement", 1, False, 0)))
                if accepted is not None:
                    (runs / task / "outcome.json").write_text(json.dumps({"accepted": accepted}))
            s = cost.summary(runs)
            self.assertEqual(s["accepted"], 1)
            self.assertEqual(s["cost_per_accepted_change_usd"], 6.0)

    def test_approve_records_the_spec_hash(self):
        from core.filetracker import FileTracker, sha256_file
        with tempfile.TemporaryDirectory() as d:
            store = Path(d)
            (store / "tasks").mkdir()
            (store / "specs" / "t9").mkdir(parents=True)
            (store / "specs" / "t9" / "spec.md").write_text("- AC-1: a field x exists\n")
            (store / "tasks" / "t9.json").write_text(json.dumps(
                {"id": "t9", "title": "x", "origin": "o", "base": "b", "state": "Draft"}))
            ft = FileTracker(store, store)
            digest = ft.approve("t9", "a person")
            self.assertEqual(digest, sha256_file(store / "specs" / "t9" / "spec.md"))
            t = ft.get("t9")
            self.assertEqual(t.spec_sha256, digest)
            self.assertEqual(ft.next_task().id, "t9")

    def test_killswitch(self):
        class T:
            ok = True

            def ping(self):
                return self.ok
        with tempfile.TemporaryDirectory() as d:
            flag = Path(d) / "STOP"
            t = T()
            self.assertIsNone(killswitch.stop_reason(flag, t))
            t.ok = False
            self.assertIn("unreachable", killswitch.stop_reason(flag, t))
            flag.write_text("x")
            self.assertIn("stop flag", killswitch.stop_reason(flag, t))


if __name__ == "__main__":
    unittest.main()
