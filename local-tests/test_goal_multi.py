# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Several goal items per session, each judged against its own check (opt-in goals.multi)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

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


def _config(home, multi: bool) -> None:
    (home / "config.yaml").write_text(json.dumps({"goals": {"multi": multi}}), encoding="utf-8")


def _manager(home, multi: bool, session_id: str) -> goals.GoalManager:
    _config(home, multi)
    mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
    mgr.set("ship the release")
    mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
    mgr.add_item("b", "tag the release", "git tag | grep v1")
    return mgr


class TestMulti(HomeCase):
    def test_one_judge_call_per_open_item(self):
        """Item a done, item b continue: a is done, b stays open, the loop continues, 2 judge calls."""
        mgr = _manager(self.home, True, "s-multi-1")

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("I wrote the changelog.")

        self.assertEqual(judge.call_count, 2)
        self.assertEqual(mgr.item("a").status, "done")
        self.assertEqual(mgr.item("a").last_verdict, "done")
        self.assertEqual(mgr.item("b").status, "open")
        self.assertIs(decision["should_continue"], True)
        self.assertEqual(mgr.state.status, "active")

    def test_done_item_is_not_judged_again(self):
        """The next turn judges only the still-open item."""
        mgr = _manager(self.home, True, "s-multi-2")

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, CONTINUE]):
            mgr.evaluate_after_turn("I wrote the changelog.")
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("Still working on the tag.")

        self.assertEqual(judge.call_count, 1)
        self.assertTrue(judge.call_args.args[0].startswith("tag the release"))
        self.assertIs(decision["should_continue"], True)
        self.assertIn("b", decision["message"])

    def test_goal_done_only_when_no_item_is_open(self):
        mgr = _manager(self.home, True, "s-multi-3")

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, CONTINUE]):
            self.assertEqual(mgr.evaluate_after_turn("one done")["status"], "active")
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]):
            decision = mgr.evaluate_after_turn("the other one too")

        self.assertEqual(decision["status"], "done")
        self.assertEqual(decision["verdict"], "done")
        self.assertEqual(mgr.state.status, "done")

    def test_continuation_prompt_names_the_open_items(self):
        mgr = _manager(self.home, True, "s-multi-4")

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, CONTINUE]):
            decision = mgr.evaluate_after_turn("I wrote the changelog.")

        prompt = decision["continuation_prompt"]
        self.assertIn("b: tag the release", prompt)
        self.assertIn("the check still fails", prompt)
        self.assertNotIn("write the changelog", prompt)

    def test_one_turn_of_budget_per_evaluation_not_per_item(self):
        mgr = _manager(self.home, True, "s-multi-5")

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE, CONTINUE]):
            mgr.evaluate_after_turn("nothing finished")

        self.assertEqual(mgr.state.turns_used, 1)

    def test_blocked_item_pauses_the_goal(self):
        mgr = _manager(self.home, True, "s-multi-6")
        blocked = ("blocked", "the tag needs a signing key", False, None, False)

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, blocked]):
            decision = mgr.evaluate_after_turn("one done, one impossible")

        self.assertEqual(decision["status"], "paused")
        self.assertEqual(mgr.state.status, "paused")
        self.assertEqual(mgr.item("b").status, "blocked")
        self.assertIn("b", decision["message"])

    def test_items_round_trip_through_state_meta(self):
        _manager(self.home, True, "s-multi-7")
        reloaded = goals.GoalManager(session_id="s-multi-7", default_max_turns=20)

        self.assertEqual([i.id for i in reloaded.state.subgoals], ["a", "b"])
        self.assertEqual(reloaded.item("b").check, "git tag | grep v1")

    def test_state_without_items_loads_unchanged(self):
        """An old state_meta row has no items key at all."""
        raw = json.dumps({"goal": "old goal", "status": "active", "max_turns": 20})

        state = goals.GoalState.from_json(raw)

        self.assertEqual(state.subgoals, [])
        self.assertEqual(state.goal, "old goal")


class TestNoAutomaticCriteria(HomeCase):
    """Parts that the judge extracts from the session goal must not become criteria of every goal item."""

    GOAL = "Build the API server and write the user manual"
    REPLY = json.dumps({"verdict": "continue", "reason": "work remains",
                        "criteria": ["Build the API server", "write the user manual"], "updates": []})

    def _judged_goal(self, multi: bool, session_id: str):
        """A goal whose first judged turn has no item yet, plus every prompt the judge model gets."""
        _config(self.home, multi)
        mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
        mgr.set(self.GOAL)
        prompts = []

        def reply(_call_llm, system, user, _timeout):
            prompts.append(system + user)
            return self.REPLY

        judge = patch("hermes_cli.goals.manager._call_goal_judge_llm", side_effect=reply)
        judge.start()
        self.addCleanup(judge.stop)
        mgr.evaluate_after_turn("Started with the server.")
        return mgr, prompts

    def test_item_judge_gets_only_the_criteria_of_the_user(self):
        mgr, prompts = self._judged_goal(True, "s-auto-1")
        self.assertEqual(mgr.state.extra_criteria(), [])

        mgr.add_item("1A", "build the API server", "curl -f localhost/health")
        decision = mgr.evaluate_after_turn("The server answers.")

        self.assertNotIn("Extra criterion", prompts[-1])
        self.assertNotIn("Additional criteria the user added", decision["continuation_prompt"])

    def test_without_multi_the_criteria_are_still_extracted(self):
        mgr, _prompts = self._judged_goal(False, "s-auto-2")
        self.assertEqual(mgr.state.extra_criteria(), ["Build the API server", "write the user manual"])


class TestMultiOff(HomeCase):
    def test_items_are_ignored_and_the_session_goal_is_judged_once(self):
        """Default off: one judge call with the session goal, the old single-goal behavior."""
        mgr = _manager(self.home, True, "s-multi-off")
        _config(self.home, False)

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("some progress")

        self.assertEqual(judge.call_count, 1)
        self.assertEqual(judge.call_args.args[0], "ship the release")
        self.assertEqual(mgr.item("a").status, "open")
        self.assertIs(decision["should_continue"], True)

    def test_done_verdict_completes_the_goal_despite_open_items(self):
        mgr = _manager(self.home, True, "s-multi-off-2")
        _config(self.home, False)

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]):
            decision = mgr.evaluate_after_turn("all shipped")

        self.assertEqual(decision["status"], "done")
        self.assertEqual(mgr.state.status, "done")

    def test_continuation_prompt_does_not_mention_items(self):
        mgr = _manager(self.home, True, "s-multi-off-3")
        _config(self.home, False)

        prompt = mgr.next_continuation_prompt()

        self.assertIn("ship the release", prompt)
        self.assertNotIn("tag the release", prompt)


class TestItemCommand(HomeCase):
    def _dispatch(self, mgr, arg):
        from hermes_cli import goal_command

        return goal_command.dispatch_goal_command(mgr, arg, authorize_gate=lambda: None)

    def test_add_list_and_remove(self):
        _config(self.home, True)
        mgr = goals.GoalManager(session_id="s-multi-cmd", default_max_turns=20)
        mgr.set("ship the release")

        added = self._dispatch(mgr, "item add a write the changelog -- check: test -s CHANGELOG.md")
        listed = self._dispatch(mgr, "items")
        removed = self._dispatch(mgr, "item rm a")

        self.assertIs(added.error, False)
        self.assertIn("test -s CHANGELOG.md", added.output)
        self.assertIn("a: write the changelog", listed.output)
        self.assertIn("removed", removed.output)
        self.assertIsNone(mgr.item("a"))

    def test_unknown_id_is_an_error_not_a_crash(self):
        _config(self.home, True)
        mgr = goals.GoalManager(session_id="s-multi-cmd-2", default_max_turns=20)
        mgr.set("ship the release")

        result = self._dispatch(mgr, "item rm nope")

        self.assertIs(result.error, True)
        self.assertIn("nope", result.output)

    def test_multi_off_treats_item_as_goal_text(self):
        _config(self.home, False)
        mgr = goals.GoalManager(session_id="s-multi-cmd-3", default_max_turns=20)
        mgr.set("ship the release")

        from hermes_cli import goal_command

        self.assertIs(goal_command.is_goal_control("items"), False)
        result = self._dispatch(mgr, "items")

        self.assertIs(result.error, False)
        self.assertEqual(mgr.state.goal, "items")
