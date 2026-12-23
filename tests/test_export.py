"""core.export: the proof that goes into git keeps every fact and leaves out bundles,
transcripts and the paths of this machine."""
import json
import tempfile
import unittest
from pathlib import Path

from core import export


class ExportTest(unittest.TestCase):
    def test_keeps_the_proof_and_drops_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            runs = root / "runs"
            t = runs / "t1"
            (t / "r1" / "test").mkdir(parents=True)
            (t / "r1" / "implement" / "out").mkdir(parents=True)
            (t / "r1" / "review-spec").mkdir(parents=True)
            (t / "state.json").write_text(json.dumps({"state": "review", "shas": {"repo": "abc"}}))
            (t / "r1" / "test" / "report.json").write_text(
                json.dumps({"log": f"{runs.resolve()}/t1/r1/test/tests.log", "home": str(Path.home())}))
            (t / "r1" / "review-spec" / "verdict.json").write_text("{}")
            (t / "r1" / "review-spec" / "session.stdout").write_text("transcript")
            (t / "r1" / "implement" / "out" / "repo.bundle").write_text("bundle")
            (t / "r1" / "implement" / "out" / "changelog.md").write_text("why")
            (runs / "_flaky" / "t1").mkdir(parents=True)
            (runs / "_flaky" / "t1" / "report.json").write_text("{}")
            out = Path(tmp) / "proof"
            files = {str(p.relative_to(out)) for p in export.export(runs, out)}
            self.assertEqual(files, {"t1/state.json", "t1/r1/test/report.json",
                                     "t1/r1/review-spec/verdict.json",
                                     "t1/r1/implement/out/changelog.md", "_flaky/t1/report.json"})
            report = (out / "t1" / "r1" / "test" / "report.json").read_text()
            self.assertNotIn(str(root.resolve()), report)
            self.assertNotIn(str(Path.home()), report)
            self.assertIn('"runs/t1/r1/test/tests.log"', report)
            self.assertEqual(json.loads((out / "t1" / "state.json").read_text())["shas"], {"repo": "abc"})


if __name__ == "__main__":
    unittest.main()
