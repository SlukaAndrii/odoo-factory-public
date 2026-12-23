import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from replay import cut
from tests.fakes import make_repo, sh

ROOT = Path(__file__).resolve().parent.parent


class CutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "factory"
        (self.root / "replay").mkdir(parents=True)
        (self.root / "replay" / "corpus.toml").write_text(
            '[[task]]\nid = "replay-x"\nrepo = "OCA/x"\npr = 7\nmodule = "m1"\ntier = "A"\n'
            'merged = "2026-11-01"\ncontamination = false\ndeps = []\nnote = ""\n')
        up = self.tmp / "upstream"
        self.base = make_repo(up)
        sh("git", "checkout", "-q", "-b", "pr", cwd=up)
        (up / "m1" / "models" / "x.py").write_text("x = 1\n")
        (up / "m1" / "tests" / "test_x.py").write_text("class TestX:\n    def test_x(self):\n        pass\n")
        sh("git", "add", "-A", cwd=up)
        sh("git", "commit", "-q", "-m", "[IMP] m1: x", cwd=up)
        sh("git", "checkout", "-q", "19.0", cwd=up)
        sh("git", "merge", "-q", "--no-ff", "-m", "Merge PR #7 into 19.0", "pr", cwd=up)
        self.merge = sh("git", "rev-parse", "HEAD", cwd=up).strip()
        sh("git", "branch", "-q", "-D", "pr", cwd=up)
        (up / "m1" / "later.py").write_text("later = 1\n")
        sh("git", "add", "-A", cwd=up)
        sh("git", "commit", "-q", "-m", "later work", cwd=up)
        self.up = up

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_prepare(self):
        pr = {"title": "Add x", "body": "Please add x.", "merged_at": "2026-11-01",
              "merge_commit_sha": self.merge, "base": {"ref": "19.0"}, "html_url": "https://x/7"}
        r = cut.prepare("replay-x", root=self.root, pr_data=pr, url=str(self.up))
        self.assertEqual(r["base"], self.base)
        origin = Path(r["origin"])
        has = lambda sha: subprocess.run(["git", "-C", str(origin), "cat-file", "-e", sha]).returncode == 0
        self.assertTrue(has(self.base))
        self.assertFalse(has(self.merge))
        self.assertEqual(sh("git", "-C", str(origin), "for-each-ref", "--format=%(refname)").split(),
                         ["refs/heads/19.0"])
        store = self.root / "store"
        self.assertTrue((store / "holdouts" / "replay-x" / "m1" / "tests" / "test_x.py").exists())
        self.assertIn("x = 1", (store / "replay" / "replay-x" / "human.diff").read_text())
        spec = (store / "specs" / "replay-x" / "spec.md").read_text()
        self.assertIn("Please add x.", spec)
        self.assertNotIn("x = 1", spec)
        task = json.loads((store / "tasks" / "replay-x.json").read_text())
        self.assertEqual((task["state"], task["ai_ready"]), ("Draft", False))

    def test_holdout_paths(self):
        self.assertEqual(cut.holdout_paths(["m1/tests/test_a.py", "m1/tests/__init__.py",
                                            "m1/models/a.py", "m2/tests/test_b.py"], "m1"),
                         ["m1/tests/test_a.py"])


if __name__ == "__main__":
    unittest.main()
