# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Model-facing goal_claim tool (opt-in goals.agent_tools).

The patch adds ``goal_claim(goal_id, claim)`` to tools/goal_tools.py. The tests show:
 - a claim without evidence (summary only) is refused and the judge is not called;
 - a claim with a failed check is refused and the judge is not called;
 - a claim with evidence makes exactly one judge call with the claim text, and a done verdict
   marks the item done;
 - a rejected verdict stores the reason on the item and in GoalManager.next_continuation_prompt().
Each test uses its own temp HERMES_HOME; nothing is written to ~/.hermes.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DONE = ("done", "the judge confirmed it", False, None, False)
REJECTED = ("continue", "the file is empty", False, None, False)

CONTINUE = ("continue", "the check still fails", False, None, False)


def _dispatch(name: str, args: dict, session_id: str) -> str:
    import tools.goal_tools
    from tools.registry import registry

    return registry.dispatch(name, args, session_id=session_id)


class TestGoalClaimTool(unittest.TestCase):
    def setUp(self):
        from hermes_cli.goals import manager as goals

        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def _config(self, *, agent_tools: bool = True, multi: bool = True) -> None:
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"agent_tools": agent_tools, "multi": multi}}), encoding="utf-8")

    def _setup(self, session_id: str) -> None:
        self._config()
        _dispatch("goal_set", {"goals": [
            {"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"}]}, session_id)

    def test_a_claim_without_evidence_is_refused_and_the_judge_is_not_called(self):
        self._setup("s-gc-1")
        with patch("hermes_cli.goals.manager.judge_goal") as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": {
                "summary": "I wrote the changelog"}}, "s-gc-1")

        self.assertIn("claim rejected", result)
        judge.assert_not_called()

    def test_a_claim_with_a_failed_check_is_refused(self):
        self._setup("s-gc-2")
        with patch("hermes_cli.goals.manager.judge_goal") as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": {
                "summary": "I wrote it",
                "checks": [{"command": "test -s CHANGELOG.md", "result": "failed",
                            "exitCode": 1}]}}, "s-gc-2")

        self.assertIn("claim rejected", result)
        judge.assert_not_called()

    def test_a_claim_with_evidence_judges_with_the_claim_text_and_marks_done(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gc-3")
        claim = {"summary": "wrote it", "checks": [{"command": "test -s CHANGELOG.md",
                                                   "result": "passed", "exitCode": 0}]}
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]) as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": claim}, "s-gc-3")

        self.assertEqual(judge.call_count, 1)
        self.assertTrue("CHANGELOG.md" in str(judge.call_args.args[1])
                        or "wrote it" in str(judge.call_args.args[1]))
        self.assertIn("confirmed", result)
        item = goals.GoalManager(session_id="s-gc-3").item("a")
        self.assertEqual(item.status, "done")

    def test_a_rejected_verdict_stores_the_reason_on_the_item_and_the_prompt(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gc-4")
        claim = {"summary": "wrote it", "checks": [{"command": "test -s CHANGELOG.md",
                                                   "result": "passed", "exitCode": 0}]}
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[REJECTED]):
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": claim}, "s-gc-4")

        self.assertIn("not confirmed", result)
        self.assertIn("the file is empty", result)
        item = goals.GoalManager(session_id="s-gc-4").item("a")
        self.assertEqual(item.status, "open")
        self.assertEqual(item.last_reason, "the file is empty")
        prompt = goals.GoalManager(session_id="s-gc-4").next_continuation_prompt()
        self.assertIn("the file is empty", prompt or "")

    def test_the_judge_receives_the_claim_text_as_the_response(self):
        self._setup("s-gc-5")
        claim = {"summary": "added 12 lines", "checks": [{"command": "wc -l CHANGELOG.md",
                                                         "result": "passed", "exitCode": 0}]}
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]) as judge:
            _dispatch("goal_claim", {"goal_id": "a", "claim": claim}, "s-gc-5")

        # second positional arg is the last_response the judge evaluates.
        judged_text = judge.call_args.args[1]
        self.assertIn("added 12 lines", judged_text)
        self.assertIn("wc -l CHANGELOG.md", judged_text)
        self.assertIn("passed", judged_text)


if __name__ == "__main__":
    unittest.main()
