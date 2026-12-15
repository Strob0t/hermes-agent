# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Model-facing goal tools goal_set, goal_status and goal_progress (opt-in goals.agent_tools).

The patch adds the toolset ``goals`` (tools/goal_tools.py) with three tools that write the same
goal items as ``/goal item``. The tests show:
 - with goals.agent_tools and goals.multi on, the 3 tools are registered and offered to a model;
 - goal_set creates the items that goal_status and GoalManager.render_items() show;
 - goal_set re-scopes an existing open id instead of refusing it, and refuses a done id;
 - goal_progress stores the step/evidence/next on the item and goal_status shows it;
 - with goals.agent_tools off the check_fn is false and no tool is offered;
 - with goals.multi off every tool returns the error text.
Each test uses its own temp HERMES_HOME; nothing is written to ~/.hermes.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DONE = ("done", "the check passed", False, None, False)

GOAL_TOOL_NAMES = ("goal_set", "goal_status", "goal_progress", "goal_claim",
                   "goal_decision", "goal_block", "goal_wait")


class HomeCase(unittest.TestCase):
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


def _config(home, *, agent_tools: bool, multi: bool) -> None:
    (home / "config.yaml").write_text(
        json.dumps({"goals": {"agent_tools": agent_tools, "multi": multi}}), encoding="utf-8")


def _dispatch(name: str, args: dict, session_id: str) -> str:
    import tools.goal_tools
    from tools.registry import registry

    return registry.dispatch(name, args, session_id=session_id)


def _error(result: str) -> str:
    return json.loads(result)["error"]


def _two_goals(session_id: str) -> str:
    return _dispatch("goal_set", {"goals": [
        {"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"},
        {"id": "b", "text": "tag the release", "check": "git tag | grep v1"},
    ]}, session_id)


class TestOptIn(HomeCase):
    def test_the_tools_are_registered_in_the_goals_toolset(self):
        import tools.goal_tools
        from tools.registry import registry
        from tools.toolsets import resolve_toolset

        self.assertEqual(registry.get_tool_names_for_toolset("goals"), sorted(GOAL_TOOL_NAMES))
        self.assertEqual(sorted(resolve_toolset("goals")), sorted(GOAL_TOOL_NAMES))

    def test_no_default_toolset_carries_them(self):
        from hermes_cli.tools_config import _get_platform_tools
        from tools.toolsets import resolve_toolset

        for name in ("hermes-cli", "hermes-api-server", "hermes-telegram", "coding"):
            self.assertFalse(set(GOAL_TOOL_NAMES) & set(resolve_toolset(name)), name)
        self.assertNotIn("goals", _get_platform_tools({}, "cli"))

    def test_agent_tools_true_offers_them(self):
        import model_tools
        import tools.goal_tools
        from tools.registry import invalidate_check_fn_cache

        _config(self.home, agent_tools=True, multi=True)
        invalidate_check_fn_cache()
        names = {td["function"]["name"] for td in model_tools.get_tool_definitions(
            enabled_toolsets=["goals"], quiet_mode=True, skip_tool_search_assembly=True)}

        self.assertLessEqual(set(GOAL_TOOL_NAMES), names)

    def test_agent_tools_false_offers_none_of_them(self):
        import model_tools
        from tools import goal_tools
        from tools.registry import invalidate_check_fn_cache

        _config(self.home, agent_tools=False, multi=True)
        invalidate_check_fn_cache()
        names = {td["function"]["name"] for td in model_tools.get_tool_definitions(
            enabled_toolsets=["goals"], quiet_mode=True, skip_tool_search_assembly=True)}

        self.assertIs(goal_tools.check_goal_tools_enabled(), False)
        self.assertFalse(set(GOAL_TOOL_NAMES) & names)

    def test_multi_off_refuses_every_tool(self):
        _config(self.home, agent_tools=True, multi=False)
        from hermes_cli.goals import AGENT_TOOLS_NEED_MULTI

        self.assertEqual(_error(_two_goals("s-gt-multi-off")), AGENT_TOOLS_NEED_MULTI)
        self.assertEqual(_error(_dispatch("goal_status", {}, "s-gt-multi-off")),
                         AGENT_TOOLS_NEED_MULTI)
        self.assertEqual(_error(_dispatch("goal_progress", {"goal_id": "a", "step": "x", "next": "y"},
                                          "s-gt-multi-off")), AGENT_TOOLS_NEED_MULTI)


class TestGoalSet(HomeCase):
    def test_it_creates_the_items_that_goal_and_goal_status_show(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        result = _two_goals("s-gt-1")

        mgr = goals.GoalManager(session_id="s-gt-1", default_max_turns=20)
        self.assertEqual([(i.id, i.text, i.check, i.status) for i in mgr.state.subgoals], [
            ("a", "write the changelog", "test -s CHANGELOG.md", "open"),
            ("b", "tag the release", "git tag | grep v1", "open"),
        ])
        rendered = mgr.render_items()
        self.assertTrue("a: write the changelog" in rendered and "b: tag the release" in rendered)
        self.assertIn("added a, b", result)
        status = _dispatch("goal_status", {}, "s-gt-1")
        self.assertTrue("a: status open" in status and "b: status open" in status)
        self.assertIn("test -s CHANGELOG.md", status)

    def test_the_session_goal_is_derived_from_the_item_texts(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-2")

        state = goals.GoalManager(session_id="s-gt-2", default_max_turns=20).state
        self.assertEqual(state.goal, "write the changelog; tag the release")
        self.assertEqual(state.status, "active")

    def test_an_existing_open_id_is_re_scoped_not_refused(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-3")
        result = _dispatch("goal_set", {"goals": [
            {"id": "a", "text": "write the changelog in German", "check": "grep -q Aenderungen CHANGELOG.md"},
        ]}, "s-gt-3")

        item = goals.GoalManager(session_id="s-gt-3", default_max_turns=20).item("a")
        self.assertEqual((item.text, item.check), ("write the changelog in German",
                                                   "grep -q Aenderungen CHANGELOG.md"))
        self.assertIn("re-scoped a", result)

    def test_a_judge_confirmed_id_is_refused(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-4")
        mgr = goals.GoalManager(session_id="s-gt-4", default_max_turns=20)
        mgr.set_item_status("a", "done", "the judge confirmed it")

        result = _dispatch("goal_set", {"goals": [
            {"id": "a", "text": "write it again", "check": "test -s CHANGELOG.md"}]}, "s-gt-4")

        self.assertIn("already done", _error(result))
        self.assertEqual(goals.GoalManager(session_id="s-gt-4").item("a").text, "write the changelog")

    def test_an_empty_list_is_refused(self):
        _config(self.home, agent_tools=True, multi=True)

        self.assertIn("at least one goal", _error(_dispatch("goal_set", {"goals": []}, "s-gt-5")))


class TestGoalProgress(HomeCase):
    def test_it_is_stored_on_the_item_and_shown_by_goal_status(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-6")
        result = _dispatch("goal_progress", {
            "goal_id": "a", "step": "wrote the first section",
            "evidence": "wc -l CHANGELOG.md -> 12", "next": "add the fix list"}, "s-gt-6")

        item = goals.GoalManager(session_id="s-gt-6", default_max_turns=20).item("a")
        self.assertEqual(item.last_progress["step"], "wrote the first section")
        self.assertEqual(item.last_progress["evidence"], "wc -l CHANGELOG.md -> 12")
        self.assertEqual(item.last_progress["next"], "add the fix list")
        self.assertIn("Progress of a recorded", result)
        status = _dispatch("goal_status", {}, "s-gt-6")
        self.assertIn("your last progress: step: wrote the first section", status)
        self.assertIn("add the fix list", status)

    def test_it_does_not_change_the_item_status(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-7")
        _dispatch("goal_progress", {"goal_id": "a", "step": "did a lot", "next": "finish"}, "s-gt-7")

        self.assertEqual(goals.GoalManager(session_id="s-gt-7").item("a").status, "open")

    def test_an_unknown_goal_id_is_refused(self):
        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-8")

        result = _dispatch("goal_progress", {"goal_id": "zz", "step": "x", "next": "y"}, "s-gt-8")

        self.assertIn("no goal item zz", _error(result))

    def test_progress_survives_a_reload_and_the_judge_loop(self):
        from hermes_cli.goals import manager as goals

        _config(self.home, agent_tools=True, multi=True)
        _two_goals("s-gt-9")
        _dispatch("goal_progress", {"goal_id": "b", "step": "created the tag",
                                    "evidence": "git tag -> v1.0", "next": "push it"}, "s-gt-9")

        mgr = goals.GoalManager(session_id="s-gt-9", default_max_turns=20)
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE, DONE]):
            decision = mgr.evaluate_after_turn("both items are done")

        self.assertEqual(decision["status"], "done")
        reloaded = goals.GoalManager(session_id="s-gt-9").item("b")
        self.assertEqual(reloaded.last_progress["step"], "created the tag")
        self.assertEqual(reloaded.status, "done")
