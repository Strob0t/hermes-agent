# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""A judge-confirmed goal item stays done on resume and on a new session goal (goals.multi)."""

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


def _confirmed(test, home, session_id: str) -> goals.GoalManager:
    """A session goal with item a judge-confirmed done and item b still open."""
    _config(home, True)
    mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
    mgr.set("ship the release")
    mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
    mgr.add_item("b", "tag the release", "git tag | grep v1")
    with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, CONTINUE]):
        mgr.evaluate_after_turn("I wrote the changelog.")
    test.assertEqual(mgr.item("a").status, "done")
    return mgr


class TestResume(HomeCase):
    def test_resume_does_not_reopen_a_done_item(self):
        mgr = _confirmed(self, self.home, "s-sticky-1")
        mgr.pause("user-paused")

        mgr.resume()

        self.assertEqual(mgr.item("a").status, "done")
        self.assertEqual(mgr.item("a").last_verdict, "done")
        self.assertEqual(mgr.item("b").status, "open")
        self.assertEqual(mgr.state.status, "active")

    def test_resume_does_not_re_judge_a_done_item(self):
        mgr = _confirmed(self, self.home, "s-sticky-2")
        mgr.pause("user-paused")
        mgr.resume()

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("still on the tag")

        self.assertEqual(judge.call_count, 1)
        self.assertTrue(judge.call_args.args[0].startswith("tag the release"))

    def test_fully_done_goal_stays_done_on_resume(self):
        mgr = _confirmed(self, self.home, "s-sticky-3")
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]):
            mgr.evaluate_after_turn("tagged it too")
        self.assertEqual(mgr.state.status, "done")

        state = mgr.resume()

        self.assertEqual(state.status, "done")
        self.assertEqual(mgr.state.status, "done")
        self.assertTrue(all(i.status == "done" for i in mgr.state.subgoals))

    def test_resume_command_reports_the_goal_stays_done(self):
        from hermes_cli import goal_command

        mgr = _confirmed(self, self.home, "s-sticky-4")
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]):
            mgr.evaluate_after_turn("tagged it too")

        result = goal_command.dispatch_goal_command(mgr, "resume", authorize_gate=lambda: None)

        self.assertIn("stays done", result.output)
        self.assertIsNone(result.prompt)
        self.assertEqual(mgr.state.status, "done")

    def test_paused_goal_with_an_open_item_still_resumes(self):
        mgr = _confirmed(self, self.home, "s-sticky-5")
        mgr.pause("user-paused")

        state = mgr.resume()

        self.assertEqual(state.status, "active")
        self.assertIsNone(state.paused_reason)


class TestNewSessionGoal(HomeCase):
    def test_set_keeps_the_done_items_done(self):
        mgr = _confirmed(self, self.home, "s-sticky-6")

        mgr.set("ship the hotfix")

        self.assertEqual(mgr.state.goal, "ship the hotfix")
        self.assertEqual(mgr.item("a").status, "done")
        self.assertEqual(mgr.item("a").last_verdict, "done")

    def test_set_drops_the_open_items_of_the_replaced_goal(self):
        mgr = _confirmed(self, self.home, "s-sticky-7")

        mgr.set("ship the hotfix")

        self.assertIsNone(mgr.item("b"))
        self.assertEqual([i.id for i in mgr.state.subgoals], ["a"])

    def test_a_done_item_is_not_judged_again_under_the_new_goal(self):
        mgr = _confirmed(self, self.home, "s-sticky-8")
        mgr.set("ship the hotfix")
        mgr.add_item("c", "bump the version", "grep 1.0.1 pyproject.toml")

        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("working on the version")

        self.assertEqual(judge.call_count, 1)
        self.assertTrue(judge.call_args.args[0].startswith("bump the version"))


class TestAddItemRefusal(HomeCase):
    def test_adding_a_done_id_again_is_refused(self):
        mgr = _confirmed(self, self.home, "s-sticky-9")

        with self.assertRaises(ValueError) as excinfo:
            mgr.add_item("a", "write the changelog again", "test -s CHANGELOG.md")

        self.assertIn("a", str(excinfo.exception))
        self.assertIn("done", str(excinfo.exception))
        self.assertEqual(mgr.item("a").status, "done")
        self.assertEqual(mgr.item("a").text, "write the changelog")

    def test_the_refusal_survives_a_new_session_goal(self):
        mgr = _confirmed(self, self.home, "s-sticky-10")
        mgr.set("ship the hotfix")

        with self.assertRaises(ValueError):
            mgr.add_item("a", "write the changelog again")

    def test_an_open_id_is_refused_as_a_plain_duplicate(self):
        mgr = _confirmed(self, self.home, "s-sticky-11")

        with self.assertRaises(ValueError) as excinfo:
            mgr.add_item("b", "tag it differently")

        self.assertIn("already exists", str(excinfo.exception))


class TestMultiOff(HomeCase):
    def test_resume_of_a_done_goal_sets_it_active_as_before(self):
        mgr = _confirmed(self, self.home, "s-sticky-off")
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]):
            mgr.evaluate_after_turn("tagged it too")
        self.assertEqual(mgr.state.status, "done")
        _config(self.home, False)

        state = mgr.resume()

        self.assertEqual(state.status, "active")
        self.assertEqual(state.turns_used, 2)  # upstream resume keeps the used turns until the budget is spent

    def test_resume_of_a_done_single_goal_sets_it_active(self):
        _config(self.home, False)
        mgr = goals.GoalManager(session_id="s-sticky-off-2", default_max_turns=20)
        mgr.set("ship the release")
        mgr.mark_done("all shipped")

        state = mgr.resume()

        self.assertEqual(state.status, "active")

    def test_set_does_not_carry_items(self):
        mgr = _confirmed(self, self.home, "s-sticky-off-3")
        _config(self.home, False)

        mgr.set("ship the hotfix")

        self.assertEqual(mgr.state.subgoals, [])
