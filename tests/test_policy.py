import datetime as dt
import unittest

from core import guards, policy
from core.guards import FileChange
from tests.test_units import RULES, mods

TODAY = dt.date(2026, 12, 19)
RULE_IDS = {r["id"] for r in RULES["rule"]}


def exc(**kw):
    e = {"rule": "sudo_or_sql", "repo": "repo", "paths": ["m1/models/stock_move.py"],
         "reason": "users without access cancel the moves", "approved_by": "A Person",
         "expires": "2026-12-31"}
    e.update(kw)
    return e


class PolicyTest(unittest.TestCase):
    def test_valid_exception(self):
        self.assertEqual(policy.problems([exc()], RULE_IDS, TODAY), [])

    def test_broken_exceptions(self):
        cases = [(exc(expires="2026-12-01"), "expired"), (exc(expires="soon"), "must be a date"),
                 (exc(reason=""), "missing reason"), (exc(rule="no_such_rule"), "no guard rule"),
                 (exc(rule="test_tampering"), "can never be lifted"),
                 (exc(rule="private_terms"), "can never be lifted"),
                 (exc(paths=["*"]), "not a wildcard"), (exc(paths=["*.py"]), "not a wildcard"), (exc(paths="m1/a.py"), "list of file paths"),
                 (exc(approved_by="agent"), "approved by a person")]
        for e, msg in cases:
            out = policy.problems([e], RULE_IDS | {"private_terms"}, TODAY)
            self.assertTrue(any(msg in x for x in out), (e, out))

    def test_guard_lifts_the_rule_only_on_named_paths(self):
        line = ["costs = self.env['stock.landed.cost'].sudo().search([])"]
        ok = FileChange("A", "m1/models/stock_move.py", 1, 0, line)
        other = FileChange("A", "m1/models/stock_picking.py", 1, 0, line)
        r = guards.check([ok], RULES, mods, exceptions=[exc()])
        self.assertTrue(r.ok, r.reasons)
        self.assertEqual(len(r.waived), 1)
        self.assertIn("exception by A Person until 2026-12-31", r.waived[0])
        r = guards.check([ok, other], RULES, mods, exceptions=[exc()])
        self.assertFalse(r.ok)
        self.assertTrue(any("m1/models/stock_picking.py" in x for x in r.reasons), r.reasons)

    def test_exception_does_not_lift_other_rules_or_never_rules(self):
        tamper = FileChange("A", "m1/models/stock_move.py", 1, 0, ["import atexit"])
        r = guards.check([tamper], RULES, mods, exceptions=[exc(), exc(rule="test_tampering")])
        self.assertFalse(r.ok)
        self.assertTrue(any(x.startswith("test_tampering") for x in r.reasons), r.reasons)

    def test_exception_is_per_repository(self):
        line = ["recs = self.sudo().search([])"]
        ch = FileChange("A", "m1/models/stock_move.py", 1, 0, line, repo="client")
        self.assertFalse(guards.check([ch], RULES, mods, exceptions=[exc()]).ok)
        self.assertTrue(guards.check([ch], RULES, mods, exceptions=[exc(repo="client")]).ok)

    def test_header_tells_agent_and_reviewers(self):
        h = policy.header([exc()])
        self.assertIn("`sudo_or_sql` is lifted in m1/models/stock_move.py", h)
        self.assertIn("reviewers check that", h)
        self.assertEqual(policy.header([]), "")
