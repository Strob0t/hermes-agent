# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""f10: the session-control goal snapshot sends every subgoal as a structured row."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals
from tui_gateway.contracts.config_free_tier_control import GoalSnapshot
from tui_gateway.methods_session_control import _safe_goal_snapshot

SID = "f10-snapshot-session"


class TestGoalSnapshotSubgoals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        (home / "config.yaml").write_text(json.dumps({"goals": {"multi": True}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def _manager(self):
        mgr = goals.GoalManager(session_id=SID, default_max_turns=20)
        mgr.set("ship the goal list")
        mgr.add_item("a", "open item with a check", "test -s a.txt")
        mgr.add_item("b", "done item", "test -s b.txt")
        mgr.add_item("c", "item that waits for the owner", "test -s c.txt")
        mgr.add_subgoal("plain extra criterion")
        mgr.set_item_status("b", "done")
        mgr.set_item_decision("c", "Which format?", ["json", "yaml"], recommendation="json")
        return mgr

    def test_snapshot_has_structured_subgoals(self):
        snap = _safe_goal_snapshot(self._manager().state)

        # The old contract field stays: all texts, list order.
        self.assertEqual(snap["subgoals"], [
            "open item with a check", "done item", "item that waits for the owner",
            "plain extra criterion",
        ])
        self.assertEqual(snap["subgoal_items"], [
            {"id": "a", "text": "open item with a check", "check": "test -s a.txt",
             "status": "open", "decision": None},
            {"id": "b", "text": "done item", "check": "test -s b.txt",
             "status": "done", "decision": None},
            {"id": "c", "text": "item that waits for the owner", "check": "test -s c.txt",
             "status": "owner",
             "decision": {"question": "Which format?", "options": ["json", "yaml"],
                          "recommendation": "json"}},
            {"id": "", "text": "plain extra criterion", "check": "",
             "status": "open", "decision": None},
        ])

    def test_snapshot_matches_the_wire_contract(self):
        snap = _safe_goal_snapshot(self._manager().state)
        model = GoalSnapshot.model_validate(snap)
        self.assertEqual([i.status for i in model.subgoal_items], ["open", "done", "owner", "open"])
        json.dumps(snap)  # the snapshot stays plain JSON


if __name__ == "__main__":
    unittest.main()
