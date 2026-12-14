"""Judge failures pause the goal loop when goals.judge.on_error is pause."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

TRANSPORT_FAIL = ("continue", "judge error: TimeoutError", False, None, True)
PARSE_FAIL = ("continue", "judge reply was not JSON", True, None, False)
GOOD = ("continue", "not yet", False, None, False)


class JudgeErrorTest(unittest.TestCase):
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

    def _evaluate(self, judge_cfg, results):
        cfg = {"goals": {"judge": judge_cfg}} if judge_cfg is not None else {}
        (self.home / "config.yaml").write_text(json.dumps(cfg))
        mgr = goals.GoalManager(session_id="s-judge-error", default_max_turns=20)
        mgr.set("finish the task")
        decisions = []
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=list(results)):
            for _ in results:
                decisions.append(mgr.evaluate_after_turn("x"))
        return mgr, decisions

    def test_default_transport_failures_keep_going(self):
        mgr, decisions = self._evaluate(None, [TRANSPORT_FAIL] * 3)
        self.assertTrue(all(d["should_continue"] for d in decisions))
        self.assertEqual(mgr.state.status, "active")

    def test_pause_after_max_errors_never_done(self):
        judge = {"on_error": "pause", "max_errors": 3}
        mgr, decisions = self._evaluate(judge, [TRANSPORT_FAIL] * 3)
        self.assertTrue(decisions[0]["should_continue"] and decisions[1]["should_continue"])
        self.assertIs(decisions[-1]["should_continue"], False)
        self.assertEqual(decisions[-1]["status"], "paused")
        self.assertEqual(mgr.state.status, "paused")
        self.assertNotEqual(mgr.state.status, "done")
        self.assertEqual(decisions[-1]["reason"], TRANSPORT_FAIL[1])

    def test_good_verdict_resets_failure_count(self):
        judge = {"on_error": "pause", "max_errors": 3}
        mgr, _ = self._evaluate(
            judge, [TRANSPORT_FAIL, TRANSPORT_FAIL, GOOD, TRANSPORT_FAIL, TRANSPORT_FAIL])
        self.assertEqual(mgr.state.status, "active")

    def test_parse_and_transport_failures_count_together(self):
        judge = {"on_error": "pause", "max_errors": 3}
        mgr, decisions = self._evaluate(judge, [PARSE_FAIL, PARSE_FAIL, TRANSPORT_FAIL])
        self.assertEqual(decisions[-1]["status"], "paused")
        self.assertEqual(mgr.state.status, "paused")


if __name__ == "__main__":
    unittest.main()
