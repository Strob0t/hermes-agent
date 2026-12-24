# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""``/goal item ...`` in the classic CLI on a gateway session (goals.multi).

The CLI holds a ``GatewayGoalManager``: a proxy with no item methods, so the item forms run whole
on the gateway. The connection here is the real ``session.automation`` executor without the socket.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gateway.session_viewer_automation import invoke
from hermes_cli.gateway_automation import GatewayGoalManager, dispatch_goal_command
from hermes_cli.goals import manager as goals

DONE = ("done", "the check passed", False, None, False)


class _Gateway:
    def __init__(self):
        self.calls = []

    def call(self, method, *, session_id, kind, call, args, kwargs):
        self.calls.append(call)
        return json.loads(json.dumps(invoke(SimpleNamespace(), kind, session_id, call, args, kwargs)))


class GatewayCliCase(unittest.TestCase):
    multi = True

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        (home / "config.yaml").write_text(json.dumps({"goals": {"multi": self.multi}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        self.gateway = _Gateway()
        self.mgr = GatewayGoalManager("s-gw-items", self.gateway)
        self.mgr.set("ship the release")

    def _goal(self, arg):
        return dispatch_goal_command(self.mgr, arg, authorize_gate=lambda: None)

    def _stored_ids(self):
        return [i.id for i in goals.GoalManager(session_id="s-gw-items").state.checked_subgoals()]


class TestItemCommands(GatewayCliCase):
    def test_add_stores_the_item_and_its_check_on_the_gateway(self):
        result = self._goal("item add a write the changelog -- check: test -s CHANGELOG.md")

        self.assertIs(result.error, False)
        self.assertIn("Goal item added: a: write the changelog — check: test -s CHANGELOG.md", result.output)
        self.assertEqual(self._stored_ids(), ["a"])
        self.assertEqual([i.id for i in self.mgr.state.checked_subgoals()], ["a"])  # the CLI's mirror too

    def test_every_list_form_shows_the_items(self):
        self._goal("item add a write the changelog -- check: test -s CHANGELOG.md")

        for arg in ("item list", "item", "items", "ITEMS", "  Item list"):
            with self.subTest(arg=arg):
                result = self._goal(arg)
                self.assertIs(result.error, False)
                self.assertIn("a: write the changelog", result.output)
        self.assertEqual(self.mgr.state.goal, "ship the release")

    def test_rm_removes_the_item(self):
        self._goal("item add a write the changelog -- check: test -s CHANGELOG.md")

        result = self._goal("item rm a")

        self.assertEqual((result.error, result.output), (False, "✓ Goal item removed: a: write the changelog"))
        self.assertEqual(self._stored_ids(), [])

    def test_an_unknown_id_is_an_error_text(self):
        result = self._goal("item rm nope")

        self.assertEqual((result.error, result.output), (True, "/goal item rm: no goal item nope"))

    def test_resume_of_a_done_goal_lists_its_items(self):
        self._goal("item add a write the changelog -- check: test -s CHANGELOG.md")
        with patch("hermes_cli.goals.manager.judge_goal", side_effect=[DONE]):
            self.mgr.evaluate_after_turn("I wrote the changelog.")
        self.assertEqual(self.mgr.state.status, "done")

        result = self._goal("resume")

        self.assertIs(result.error, False)
        self.assertIsNone(result.prompt)
        self.assertIn("Goal stays done", result.output)
        self.assertIn("a: write the changelog", result.output)


class TestMultiOff(GatewayCliCase):
    multi = False

    def test_item_words_stay_goal_text(self):
        result = self._goal("item list")

        self.assertIs(result.error, False)
        self.assertEqual(self.mgr.state.goal, "item list")
        self.assertNotIn("command", self.gateway.calls)


if __name__ == "__main__":
    unittest.main()
