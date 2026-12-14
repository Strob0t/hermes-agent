# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Relay of the judge's continue reason: off by default, on with goals.relay_judge_feedback."""
import os
import tempfile
import unittest
from unittest.mock import patch

from hermes_cli.goals import manager as goals

REASON = "the regression test for the empty-input case is still missing"


def _turn(session, reason, *, transport_failed=False):
    mgr = goals.GoalManager(session_id=session, default_max_turns=5)
    mgr.set("port the feature")
    verdict = ("continue", reason, False, None, transport_failed)
    with patch.object(goals, "judge_goal", return_value=verdict):
        return mgr.evaluate_after_turn("work in progress")


class JudgeFeedbackTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="goal-feedback-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def _enable_relay(self):
        with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write("goals:\n  relay_judge_feedback: true\n")

    def test_default_does_not_relay(self):
        decision = _turn("fb-off", REASON)
        self.assertIs(decision["should_continue"], True)
        self.assertNotIn(REASON, decision["continuation_prompt"])

    def test_opt_in_relays_reason_and_persists(self):
        self._enable_relay()
        decision = _turn("fb-on", REASON)
        self.assertIs(decision["should_continue"], True)
        self.assertIn(REASON, decision["continuation_prompt"])
        self.assertEqual(goals.load_goal("fb-on").last_judge_reason, REASON)

    def test_opt_in_skips_judge_failures(self):
        self._enable_relay()
        decision = _turn("fb-err", "judge error: TimeoutError", transport_failed=True)
        self.assertNotIn("judge error", decision["continuation_prompt"])
        decision = _turn("fb-placeholder", "auxiliary client unavailable")
        self.assertNotIn("auxiliary client unavailable", decision["continuation_prompt"])


if __name__ == "__main__":
    unittest.main()
