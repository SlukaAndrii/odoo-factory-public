import json
import shutil
import tempfile
import unittest
from pathlib import Path

from core.dispatcher import Dispatcher
from tests.fakes import FakeOdooAdapter, FakeWorkspace, session_result
from tests.test_dispatcher import Base, commit, heads_of
from tests.fakes import answer


class ExperimentTest(Base):
    """Checklist 9.3: switch a mechanism off; the defect must get through only then."""

    def defect_agent(self, find=True):
        def agent(stage, h, prompt):
            if stage == "implement":
                commit(h, "m1/models/x.py", "x = 1\n")
            else:
                sev = "critical" if find and "Review pass: spec" in prompt else None
                answer(h, {"commit": heads_of(h)["repo"], "criteria": {"AC-1": "not_met" if sev else "met"},
                           "findings": [{"severity": sev, "file": "m1/models/x.py", "line": 1,
                                         "summary": "wrong", "verified": True}] if sev else []})
            return session_result()
        return agent

    def run_exp(self, off, holdouts_ok=False, find=True):
        self.task.holdouts = self.tmp / "holdouts"
        self.task.holdouts.mkdir(exist_ok=True)
        ws = FakeWorkspace(self.tmp / ("ws-" + "-".join(off)), self.defect_agent(find))
        ad = FakeOdooAdapter(self.cfg, ws, holdouts_ok)
        out = self.tmp / "exp" / "-".join(off or ["none"])
        d = Dispatcher(self.cfg, ad, disabled=frozenset(off), runs_dir=out)
        return d.run_task(self.task), ws, out

    def test_each_layer_alone_blocks_and_nothing_blocks_without_both(self):
        self.assertEqual(self.run_exp(["holdouts"])[0], "handed_back")             # review catches
        self.assertEqual(self.run_exp(["reviews"])[0], "handed_back")              # holdouts catch
        result, ws, out = self.run_exp(["holdouts", "reviews"])
        self.assertEqual(result, "review")                                         # gets through
        self.assertFalse([r for r in ws.started if "review" in r or "holdout" in r])
        ev = json.loads((out / "t1" / "evidence.json").read_text())
        self.assertEqual(ev["facts"]["disabled"], ["holdouts", "reviews"])

    def test_experiment_runs_never_touch_the_real_runs(self):
        self.run_exp(["holdouts"])
        self.assertFalse((self.cfg.path("runs") / "t1").exists())

    def test_switches_need_a_separate_runs_dir_and_known_names(self):
        ad = FakeOdooAdapter(self.cfg, FakeWorkspace(self.tmp / "w", self.defect_agent()))
        with self.assertRaises(ValueError):
            Dispatcher(self.cfg, ad, disabled=frozenset({"holdouts"}))
        with self.assertRaises(ValueError):
            Dispatcher(self.cfg, ad, disabled=frozenset({"guard"}), runs_dir=self.tmp / "x")
