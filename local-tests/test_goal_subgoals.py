# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Structured subgoals: one list carries extra criteria (no check) and goal items (with a check)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals
from hermes_cli.goal_subgoals import Subgoal, subgoal_texts

DONE = ("done", "the check passed", False, None, False)
CONTINUE = ("continue", "the check still fails", False, None, False)


class HomeCase(unittest.TestCase):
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

    def config(self, **goals_cfg):
        (self.home / "config.yaml").write_text(json.dumps({"goals": goals_cfg}), encoding="utf-8")

    def manager(self, session_id, **goals_cfg):
        self.config(**goals_cfg)
        mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
        mgr.set("ship the release")
        return mgr


class TestSubgoals(HomeCase):
    def test_old_state_with_items_loads_as_subgoals(self):
        raw = json.dumps({
            "goal": "old", "subgoals": ["plain criterion"],
            "items": [{"id": "a", "text": "write it", "check": "test -s f", "status": "owner",
                       "decision": {"question": "which?"}}],
        })

        state = goals.GoalState.from_json(raw)

        self.assertEqual([s.text for s in state.subgoals], ["plain criterion", "write it"])
        self.assertEqual(state.subgoals[0], Subgoal(text="plain criterion"))
        self.assertEqual((state.subgoals[1].id, state.subgoals[1].status, state.subgoals[1].decision),
                         ("a", "owner", {"question": "which?"}))
        saved = json.loads(state.to_json())
        self.assertEqual(saved["subgoals"][0], "plain criterion")
        self.assertIsInstance(saved["subgoals"][1], dict)
        self.assertNotIn("items", saved)

    def test_subgoal_without_check_is_an_extra_criterion(self):
        mgr = self.manager("s-sg-2")
        mgr.add_subgoal("cite the changelog")
        seen = []

        def judge(goal, response, **kw):
            seen.append(kw.get("subgoals"))
            return DONE

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=judge):
            decision = mgr.evaluate_after_turn("done")

        self.assertEqual(seen, [["cite the changelog"]])
        self.assertEqual(decision["status"], "done")
        self.assertEqual(subgoal_texts(mgr.state), ["cite the changelog"])

    def test_subgoal_with_check_is_judged_alone(self):
        mgr = self.manager("s-sg-3", multi=True)
        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
        targets = []

        def judge(goal, response, **kw):
            targets.append(goal)
            return DONE

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=judge):
            decision = mgr.evaluate_after_turn("done")

        self.assertEqual(len(targets), 1)
        self.assertTrue(targets[0].startswith("write the changelog"))
        self.assertEqual(mgr.item("a").status, "done")
        self.assertEqual(decision["status"], "done")

    def test_goal_set_writes_subgoals(self):
        from tools import goal_tools

        self.config(multi=True, agent_tools=True)
        goal_tools.goal_set([{"id": "a", "text": "write it", "check": "test -s f"}], session_id="s-sg-4")

        mgr = goals.GoalManager(session_id="s-sg-4", default_max_turns=20)
        self.assertEqual([(s.id, s.text, s.check) for s in mgr.state.subgoals],
                         [("a", "write it", "test -s f")])

    def test_goal_set_reopens_an_answered_owner_subgoal(self):
        from tools import goal_tools

        self.config(multi=True, agent_tools=True)
        goal_tools.goal_set([{"id": "a", "text": "write it", "check": "test -s f"}], session_id="s-sg-5")
        mgr = goals.GoalManager(session_id="s-sg-5", default_max_turns=20)
        mgr.set_item_decision("a", "which format?", ["json", "yaml"])
        self.assertEqual(mgr.item("a").status, "owner")

        goal_tools.goal_set([{"id": "a", "text": "write it as json", "check": "test -s f"}],
                            session_id="s-sg-5")

        item = goals.GoalManager(session_id="s-sg-5", default_max_turns=20).item("a")
        self.assertEqual(item.status, "open")
        self.assertEqual(item.decision["question"], "which format?")

    def test_unchecked_subgoals_reach_the_item_judge(self):
        mgr = self.manager("s-sg-6", multi=True)
        mgr.add_subgoal("cite the changelog")
        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
        seen = []

        def judge(goal, response, **kw):
            seen.append(kw.get("subgoals"))
            return CONTINUE

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=judge):
            mgr.evaluate_after_turn("working")

        self.assertEqual(seen, [["cite the changelog"]])

    def test_continuation_prompt_names_goal_decision(self):
        mgr = self.manager("s-sg-7", multi=True, agent_tools=True)
        mgr.add_subgoal("cite the changelog")
        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")

        prompt = mgr.next_continuation_prompt()

        self.assertIn("record it with goal_decision and continue with the other items", prompt)
        self.assertIn("Stop only when no item can move.", prompt)
        self.assertNotIn("say so clearly and stop", prompt)
        self.assertIn("cite the changelog", prompt)

        self.config(multi=True, agent_tools=False)
        base = mgr.next_continuation_prompt()
        self.assertIn("say so clearly and stop", base)
        self.assertNotIn("goal_decision", base)


if __name__ == "__main__":
    unittest.main()
