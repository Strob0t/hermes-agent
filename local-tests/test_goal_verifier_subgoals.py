"""goals.judge.verifier_subgoals: /subgoal criteria reach the verifier child's prompt when on."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli import goal_verifier

from hermes_cli.goals import manager as goals

SUB = "the file out.txt must end with a newline"
OK = ("done", "ok", False, None, False)


class VerifierSubgoalsTest(unittest.TestCase):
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

    def _contract_text_sent(self, **judge_keys) -> str:
        judge = {"mode": "verifier", **judge_keys}
        (self.home / "config.yaml").write_text(json.dumps({"goals": {"judge": judge}}), encoding="utf-8")
        mgr = goals.GoalManager(session_id="vs")
        with patch.object(goal_verifier, "run_verifier", return_value=OK) as run:
            mgr._judge_target("write the file", "done it", subgoals=[SUB])
        return run.call_args.kwargs["contract_text"]

    def test_default_keeps_subgoals_out_of_the_verifier(self):
        self.assertNotIn(SUB, self._contract_text_sent())

    def test_opt_in_hands_subgoals_to_the_verifier(self):
        self.assertIn(SUB, self._contract_text_sent(verifier_subgoals=True))

    def test_opt_in_without_subgoals_sends_no_criteria(self):
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"judge": {"mode": "verifier", "verifier_subgoals": True}}}), encoding="utf-8")
        mgr = goals.GoalManager(session_id="vs2")
        with patch.object(goal_verifier, "run_verifier", return_value=OK) as run:
            mgr._judge_target("write the file", "done it")

        self.assertEqual(run.call_args.kwargs["contract_text"], "")


if __name__ == "__main__":
    unittest.main()
