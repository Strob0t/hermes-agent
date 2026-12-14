# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""A verifier that cannot run never falls back to the llm judge (goals.judge.verifier_fallback)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

CONTINUE = ("continue", "not yet", False, None, False)
DONE = ("done", "verifier: the file exists", False, None, False)


class _HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def _config(self, judge: dict) -> None:
        (self.home / "config.yaml").write_text(json.dumps({"goals": {"judge": judge}}), encoding="utf-8")

    def _manager(self, judge: dict, session_id: str) -> goals.GoalManager:
        self._config(judge)
        mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
        mgr.set("create /tmp/report.txt")
        return mgr


class TestFailClosed(_HomeCase):
    """verifier mode + verifier_fallback none: the llm judge is never asked."""

    def test_no_llm_judge_call_and_the_verdict_is_not_done(self):
        mgr = self._manager({"mode": "verifier", "verifier_fallback": "none"}, "s-fc-1")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None) as verifier, \
                patch("hermes_cli.goals.manager.judge_goal") as judge:
            decision = mgr.evaluate_after_turn("I created the file, trust me.")

        judge.assert_not_called()
        self.assertEqual(verifier.call_count, 1)
        self.assertNotEqual(decision["verdict"], "done")
        self.assertEqual(decision["verdict"], "continue")
        self.assertIs(decision["should_continue"], True)
        self.assertNotEqual(mgr.state.status, "done")

    def test_it_counts_as_a_judge_failure(self):
        mgr = self._manager({"mode": "verifier", "verifier_fallback": "none"}, "s-fc-2")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.manager.judge_goal"):
            mgr.evaluate_after_turn("claim 1")

        self.assertEqual(mgr.state.consecutive_judge_failures, 1)
        self.assertEqual(mgr.state.consecutive_transport_failures, 1)
        self.assertEqual(mgr.state.consecutive_parse_failures, 0)

    def test_pause_after_max_errors(self):
        judge_cfg = {"mode": "verifier", "verifier_fallback": "none",
                     "on_error": "pause", "max_errors": 2}
        mgr = self._manager(judge_cfg, "s-fc-3")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.manager.judge_goal") as judge:
            first = mgr.evaluate_after_turn("claim 1")
            second = mgr.evaluate_after_turn("claim 2")

        judge.assert_not_called()
        self.assertIs(first["should_continue"], True)
        self.assertIs(second["should_continue"], False)
        self.assertEqual(second["status"], "paused")
        self.assertEqual(mgr.state.status, "paused")
        self.assertNotEqual(mgr.state.status, "done")

    def test_a_real_verifier_verdict_still_decides(self):
        mgr = self._manager({"mode": "verifier", "verifier_fallback": "none"}, "s-fc-4")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=DONE), \
                patch("hermes_cli.goals.manager.judge_goal") as judge:
            decision = mgr.evaluate_after_turn("I created the file.")

        judge.assert_not_called()
        self.assertEqual(decision["status"], "done")
        self.assertEqual(mgr.state.status, "done")

    def test_a_good_verifier_turn_resets_the_failure_count(self):
        mgr = self._manager({"mode": "verifier", "verifier_fallback": "none"}, "s-fc-5")

        with patch("hermes_cli.goal_verifier.run_verifier", side_effect=[None, CONTINUE]), \
                patch("hermes_cli.goals.manager.judge_goal"):
            mgr.evaluate_after_turn("claim 1")
            mgr.evaluate_after_turn("claim 2")

        self.assertEqual(mgr.state.consecutive_judge_failures, 0)

    def test_it_logs_the_fail_closed_line_at_info(self):
        mgr = self._manager({"mode": "verifier", "verifier_fallback": "none"}, "s-fc-6")

        with self.assertLogs("hermes_cli.goals", level="INFO") as logs, \
                patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.manager.judge_goal"):
            mgr.evaluate_after_turn("claim 1")

        self.assertIn("goal verifier: unavailable, fail-closed (no llm fallback)", "\n".join(logs.output))


class TestDefaultFallback(_HomeCase):
    def test_default_falls_back_to_the_llm_judge(self):
        mgr = self._manager({"mode": "verifier"}, "s-fc-default")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("I created the file.")

        judge.assert_called_once()
        self.assertIs(decision["should_continue"], True)
        self.assertEqual(mgr.state.consecutive_judge_failures, 0)

    def test_explicit_llm_falls_back_as_before(self):
        mgr = self._manager({"mode": "verifier", "verifier_fallback": "llm"}, "s-fc-llm")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("I created the file.")

        judge.assert_called_once()

    def test_llm_mode_never_asks_the_verifier(self):
        mgr = self._manager({"verifier_fallback": "none"}, "s-fc-llm-mode")

        with patch("hermes_cli.goal_verifier.run_verifier") as verifier, \
                patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("I created the file.")

        verifier.assert_not_called()
        judge.assert_called_once()


class TestFallbackSetting(_HomeCase):
    def test_defaults_to_llm(self):
        from hermes_cli import goal_verifier

        self._config({"mode": "verifier"})

        self.assertEqual(goal_verifier.verifier_fallback(), "llm")

    def test_none_is_read(self):
        from hermes_cli import goal_verifier

        self._config({"mode": "verifier", "verifier_fallback": "NONE"})

        self.assertEqual(goal_verifier.verifier_fallback(), "none")

    def test_garbage_falls_back_to_llm(self):
        from hermes_cli import goal_verifier

        self._config({"mode": "verifier", "verifier_fallback": 42})

        self.assertEqual(goal_verifier.verifier_fallback(), "llm")


if __name__ == "__main__":
    unittest.main()
