"""goals.park_on_background: a continue verdict with a running background process parks the goal.

With ``goals.multi`` the item judge cannot return ``wait`` (it owns no session), so a loop whose
worker started a background process re-pokes the worker every turn. With the key on, the goal is
parked on that process session; with it off nothing changes.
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
from hermes_cli.goals import manager as goals
from terminal_backends.process_registry import process_registry

BG = [{"pid": 4242, "session_id": "proc_abc", "status": "running", "command": "sleep 90"}]


class ParkOnBackgroundTest(unittest.TestCase):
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

    def _decide(self, **goal_keys):
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"multi": True, **goal_keys}}), encoding="utf-8")
        waiting = patch.object(goals, "_session_waiting", lambda sid: True)
        waiting.start()
        self.addCleanup(waiting.stop)
        mgr = goals.GoalManager(session_id="park-test")
        mgr.set("make the file")
        mgr.add_item("a", "the file exists", check="cat file")
        verdict = ("continue", "file missing", False, None, False)
        with patch.object(mgr, "_judge_target", return_value=verdict):
            return mgr, mgr.evaluate_after_turn("started it", background_processes=BG)

    def test_default_continues_with_a_running_background_process(self):
        mgr, decision = self._decide()

        self.assertIs(decision["should_continue"], True)
        self.assertIsNone(mgr.state.waiting_on_session)

    def test_opt_in_parks_on_the_background_session(self):
        mgr, decision = self._decide(park_on_background=True)

        self.assertIs(decision["should_continue"], False)
        self.assertEqual(decision["verdict"], "wait")
        self.assertEqual(mgr.state.waiting_on_session, "proc_abc")

    def test_opt_in_without_a_background_process_continues(self):
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"multi": True, "park_on_background": True}}), encoding="utf-8")
        mgr = goals.GoalManager(session_id="park-test-2")
        mgr.set("make the file")
        mgr.add_item("a", "the file exists", check="cat file")
        verdict = ("continue", "file missing", False, None, False)
        with patch.object(mgr, "_judge_target", return_value=verdict):
            decision = mgr.evaluate_after_turn("did nothing", background_processes=[])

        self.assertIs(decision["should_continue"], True)

    def _decide_over_the_gateway(self, owner):
        """The classic CLI's call: the gateway owns the processes and looks them up itself."""
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"multi": True, "park_on_background": True}}), encoding="utf-8")
        mgr = goals.GoalManager(session_id="park-cli")
        mgr.set("make the file")
        mgr.add_item("a", "the file exists", check="cat file")
        verdict = ("continue", "file missing", False, None, False)
        rows = [{**BG[0], "owner_task_id": owner}]
        with patch.object(goals, "_session_waiting", lambda sid: True), \
                patch.object(goals.GoalManager, "_judge_target", return_value=verdict), \
                patch.object(process_registry, "list_sessions", return_value=rows):
            return invoke(SimpleNamespace(), "goal", "park-cli", "evaluate_after_turn", ["started it"], {})["value"]

    def test_opt_in_parks_a_classic_cli_goal_on_a_gateway(self):
        decision = self._decide_over_the_gateway("park-cli")

        self.assertEqual(decision["verdict"], "wait")
        self.assertIs(decision["should_continue"], False)

    def test_process_of_another_session_does_not_park_a_classic_cli_goal(self):
        self.assertIs(self._decide_over_the_gateway("other-session")["should_continue"], True)


if __name__ == "__main__":
    unittest.main()
