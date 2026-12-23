"""Only a person signs: approve, except and decide refuse an agent session or a missing terminal."""
import unittest

from core import human
from core.dispatcher import main


class HumanTest(unittest.TestCase):
    def test_agent_session_is_refused(self):
        for var in human.AGENT_ENV:
            self.assertIn("agent session", human.confirm("t1", "x", {var: "1"}, True, lambda _: "t1"))

    def test_no_terminal_is_refused(self):
        self.assertIn("no terminal", human.confirm("t1", "x", {}, False, lambda _: "t1"))

    def test_person_must_type_the_task_id(self):
        self.assertEqual(human.confirm("t1", "x", {}, True, lambda _: "yes"), "not confirmed")
        self.assertIsNone(human.confirm("t1", "x", {}, True, lambda _: " t1\n"))

    def test_cli_refuses_here(self):
        # the test itself runs without a person at a terminal
        for argv in (["approve", "smoke-01", "--by", "x"],
                     ["decide", "smoke-01", "--accept", "--by", "x"],
                     ["except", "smoke-01", "--rule", "sudo_or_sql", "--path", "a/b.py", "--reason", "r",
                      "--by", "x", "--expires", "2099-01-01"]):
            self.assertEqual(main(argv), 3, argv)


if __name__ == "__main__":
    unittest.main()
