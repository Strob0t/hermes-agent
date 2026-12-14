# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Model-facing goal_decision and goal_block tools (opt-in goals.agent_tools).

The patch adds ``goal_decision`` and ``goal_block`` to tools/goal_tools.py. The tests show:
 - goal_decision marks the item as ``owner`` and stores the question, options and recommendation;
 - goal_block marks the item as ``blocked`` and stores the reason;
 - the goal loop keeps going with the other items: the item that is still open is judged, and the
   session goal is not done while an owner or blocked item remains;
 - goal_status shows the open decision and the blocked reason;
 - a done item is refused and an unknown id is refused.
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
CONTINUE = ("continue", "the check still fails", False, None, False)


def _dispatch(name: str, args: dict, session_id: str) -> str:
    import tools.goal_tools
    from tools.registry import registry

    return registry.dispatch(name, args, session_id=session_id)


class TestGoalDecisionBlock(unittest.TestCase):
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
            {"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"},
            {"id": "b", "text": "tag the release", "check": "git tag | grep v1"}]}, session_id)

    def test_goal_decision_marks_the_item_owner_and_stores_the_decision(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gd-1")
        result = _dispatch("goal_decision", {
            "goal_id": "a", "question": "ship 1.0 or hold?",
            "options": ["ship", "hold"], "recommendation": "ship"}, "s-gd-1")

        item = goals.GoalManager(session_id="s-gd-1").item("a")
        self.assertEqual(item.status, "owner")
        self.assertEqual(item.decision["question"], "ship 1.0 or hold?")
        self.assertEqual(item.decision["options"], ["ship", "hold"])
        self.assertEqual(item.decision["recommendation"], "ship")
        self.assertIn("Decision recorded on a", result)
        status = _dispatch("goal_status", {}, "s-gd-1")
        self.assertIn("ship 1.0 or hold?", status)
        self.assertIn("owner", status)

    def test_goal_block_marks_the_item_blocked_and_stores_the_reason(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gd-2")
        result = _dispatch("goal_block", {
            "goal_id": "b", "reason": "no tag access, tried 3 times"}, "s-gd-2")

        item = goals.GoalManager(session_id="s-gd-2").item("b")
        self.assertEqual(item.status, "blocked")
        self.assertEqual(item.last_reason, "no tag access, tried 3 times")
        self.assertIn("marked blocked", result)
        status = _dispatch("goal_status", {}, "s-gd-2")
        self.assertIn("no tag access, tried 3 times", status)

    def test_the_loop_keeps_going_with_the_other_items(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gd-3")
        _dispatch("goal_decision", {"goal_id": "a", "question": "ship or hold?"}, "s-gd-3")
        _dispatch("goal_block", {"goal_id": "b", "reason": "no tag access"}, "s-gd-3")

        # no open items are left, so the session pauses on the owner item rather than finishing.
        mgr = goals.GoalManager(session_id="s-gd-3", default_max_turns=20)
        self.assertEqual([i.status for i in mgr.state.subgoals], ["owner", "blocked"])
        self.assertNotEqual(mgr.state.status, "done")

    def test_a_done_item_is_refused(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gd-4")
        mgr = goals.GoalManager(session_id="s-gd-4", default_max_turns=20)
        mgr.set_item_status("a", "done", "confirmed")

        self.assertIn("already done", _dispatch(
            "goal_decision", {"goal_id": "a", "question": "x"}, "s-gd-4"))
        self.assertIn("already done", _dispatch(
            "goal_block", {"goal_id": "a", "reason": "x"}, "s-gd-4"))

    def test_an_unknown_id_is_refused(self):
        self._setup("s-gd-5")

        self.assertIn("no goal item zz", _dispatch(
            "goal_decision", {"goal_id": "zz", "question": "x"}, "s-gd-5"))
        self.assertIn("no goal item zz", _dispatch(
            "goal_block", {"goal_id": "zz", "reason": "x"}, "s-gd-5"))

    def test_the_other_item_is_still_judged(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gd-6")
        _dispatch("goal_decision", {"goal_id": "a", "question": "ship or hold?"}, "s-gd-6")

        mgr = goals.GoalManager(session_id="s-gd-6", default_max_turns=20)
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]) as judge:
            decision = mgr.evaluate_after_turn("b is finished")

        self.assertEqual(judge.call_count, 1)
        self.assertEqual(goals.GoalManager(session_id="s-gd-6").item("b").status, "done")
        # a stays owner; the session is not done because a waits for the owner.
        self.assertEqual(goals.GoalManager(session_id="s-gd-6").item("a").status, "owner")
        self.assertNotEqual(decision["status"], "done")

    def test_blocked_item_gets_no_judge_call_and_the_open_item_gets_a_continuation(self):
        from hermes_cli.goals import manager as goals

        self._setup("s-gd-7")
        _dispatch("goal_block", {"goal_id": "a", "reason": "no access"}, "s-gd-7")

        mgr = goals.GoalManager(session_id="s-gd-7", default_max_turns=20)
        with patch("hermes_cli.goals.manager.judge_goal",
                   return_value=("continue", "tag missing", False, None, False)) as judge:
            decision = mgr.evaluate_after_turn("still working on b")

        self.assertEqual(judge.call_count, 1)
        self.assertTrue(judge.call_args.args[0].startswith("tag the release"))
        self.assertIs(decision["should_continue"], True)
        self.assertIn("tag the release", decision["continuation_prompt"])
        work_lines = [line for line in decision["continuation_prompt"].splitlines()
                      if line.startswith("- [")]
        self.assertTrue(work_lines and not any("write the changelog" in line for line in work_lines))
        self.assertEqual(goals.GoalManager(session_id="s-gd-7").item("a").status, "blocked")


if __name__ == "__main__":
    unittest.main()
