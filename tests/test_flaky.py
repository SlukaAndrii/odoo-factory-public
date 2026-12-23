import unittest

from core.flaky import summarize


def rec(i, tests=True, hold=None, run=8, s=40.0):
    hold = hold if hold is not None else {"m:T.a": True, "m:T.b": True}
    return {"i": i, "seconds": s, "tests_passed": tests, "tests_run": run,
            "holdouts": hold, "holdouts_passed": all(hold.values())}


class FlakyTest(unittest.TestCase):
    def test_stable(self):
        s = summarize([rec(i) for i in range(1, 6)])
        self.assertEqual((s["runs"], s["runs_with_a_failure"], s["flake_rate"]), (5, 0, 0.0))
        self.assertEqual(s["unstable_hidden_tests"], [])

    def test_one_flaky_hidden_test_and_one_failed_module_run(self):
        runs = [rec(1), rec(2, hold={"m:T.a": False, "m:T.b": True}), rec(3, tests=False), rec(4)]
        s = summarize(runs)
        self.assertEqual(s["failed_runs"], [2, 3])
        self.assertEqual(s["flake_rate"], 0.5)
        self.assertEqual(s["unstable_hidden_tests"], ["m:T.a"])
        self.assertEqual(s["always_failing_hidden_tests"], [])

    def test_always_failing_is_not_flaky(self):
        s = summarize([rec(i, hold={"m:T.a": False}) for i in range(1, 4)])
        self.assertEqual(s["unstable_hidden_tests"], [])
        self.assertEqual(s["always_failing_hidden_tests"], ["m:T.a"])
