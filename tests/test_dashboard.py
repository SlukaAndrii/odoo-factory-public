import json
import tempfile
import unittest
from pathlib import Path

from core import dashboard


def w(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj))


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def task(self, tid, events, state, rounds=1, **files):
        d = self.runs / tid
        w(d / "events.jsonl", "\n".join(json.dumps(e) for e in events) + "\n")
        w(d / "state.json", state)
        for n in range(1, rounds + 1):
            w(d / f"r{n}" / "implement" / "cost.json",
              {"cost_usd": 0.5, "wall_s": 10, "num_turns": 3, "cost_known": True})
            w(d / f"r{n}" / "guard" / "guard.json", {"ok": True, "changed_lines": 4})
            w(d / f"r{n}" / "test" / "report.json",
              {"has_summary": True, "failed": 0, "errors": 0, "run": 3})
            w(d / f"r{n}" / "review-spec" / "cost.json",
              {"cost_usd": 0.25, "wall_s": 5, "num_turns": 2, "cost_known": True})
        for name, obj in files.items():
            w(d / name.replace("__", "/"), obj)
        return d

    def test_attempts_from_events(self):
        ev = [{"event": "claim"}, {"event": "commits", "round": 1, "shas": {"repo": "a" * 40}},
              {"event": "commits", "round": 2, "shas": {"repo": "b" * 40}},
              {"event": "handback", "reason": "x"},
              {"event": "claim"}, {"event": "commits", "round": 3, "shas": {"repo": "c" * 40}},
              {"event": "claim"}, {"event": "commits", "round": 4, "shas": {"repo": "d" * 40}},
              {"event": "ready", "pr": "local://t"}]
        a = dashboard._attempts(ev)
        self.assertEqual([(x["rounds"], x["result"]) for x in a],
                         [([1, 2], "handback"), ([3], "unfinished"), ([4], "ready")])

    def test_candidate_commit_starts_a_run_in_old_logs(self):
        ev = [{"event": "commits", "round": 1, "source": "candidate"}, {"event": "ready"},
              {"event": "commits", "round": 2, "source": "candidate"},
              {"event": "commits", "round": 3, "source": "candidate"}, {"event": "ready"}]
        self.assertEqual([x["result"] for x in dashboard._attempts(ev)], ["ready", "unfinished", "ready"])

    def test_verdicts_costs_and_review_share(self):
        self.task("t-ok", [{"event": "commits", "round": 1}, {"event": "ready"}], {"state": "review"})
        self.task("t-rej", [{"event": "commits", "round": 1}, {"event": "handback"}],
                  {"state": "handed_back", "reason": "REJECTED (fixed candidate): x"},
                  **{"rejected.json": {"verdict": "REJECTED"}})
        self.task("t-acc", [{"event": "commits", "round": 1}, {"event": "ready"}], {"state": "review"},
                  **{"outcome.json": {"accepted": True, "by": "a person"}})
        d = dashboard.collect(self.runs)
        self.assertEqual({t["id"]: t["verdict"] for t in d["tasks"]},
                         {"t-ok": "READY", "t-rej": "REJECTED", "t-acc": "ACCEPTED"})
        self.assertAlmostEqual(d["total_cost"], 2.25)
        self.assertAlmostEqual(d["review_share"], 0.75 / 2.25)
        self.assertEqual(d["accepted"], 1)
        self.assertAlmostEqual(d["cost_per_accepted"], 2.25)

    def test_model_text_is_escaped(self):
        evil = "<script>alert(1)</script><img src=x onerror=alert(2)>"
        self.task("t1", [{"event": "commits", "round": 1}, {"event": "handback", "reason": evil}],
                  {"state": "handed_back", "reason": evil},
                  **{"evidence.json": {"facts": {"verdicts": [{"reviewer": "spec", "findings": [
                      {"severity": "critical", "summary": evil}]}]}},
                     "r1__review-spec__verdict.json": {"findings": [{"severity": "critical", "summary": evil}],
                                                       "criteria": {"AC-1": "not_met"}}})
        page = dashboard.render(dashboard.collect(self.runs))
        self.assertNotIn("<script>", page)
        self.assertNotIn("<img", page)
        self.assertIn("&lt;script&gt;", page)

    def test_build_writes_the_page_and_ignores_private_dirs(self):
        self.task("t1", [], {"state": "review"})
        (self.runs / "_validate" / "x").mkdir(parents=True)
        page = dashboard.build(self.runs)
        self.assertTrue(page.exists())
        self.assertNotIn("_validate", page.read_text())
