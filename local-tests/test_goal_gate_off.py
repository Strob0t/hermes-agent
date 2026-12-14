# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""goals.owner_gate off: a hold stored while the gate was on does not block the goal."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from hermes_cli.goals import manager as goals

from test_goal_owner_gate import CONTINUE, _HomeCase, _config


class TestGateOffStoredHold(_HomeCase):
    def test_gate_off_ignores_a_stored_awaiting_go(self):
        _config(self.home, owner_gate=True)
        mgr = goals.GoalManager(session_id="s-gate-off-hold", default_max_turns=20)
        mgr.set("write the report")
        assert goals.load_goal("s-gate-off-hold").awaiting_go is True

        _config(self.home, owner_gate=False)
        with patch.object(goals, "judge_goal", side_effect=[CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("I started on it.")

        state = goals.load_goal("s-gate-off-hold")
        assert (state.status, state.awaiting_go, state.paused_reason) == ("active", False, None)
        assert decision["should_continue"] is True and decision["status"] == "active"
        assert judge.call_count == 1

    def test_gate_off_ignores_a_stored_owner_message_pause(self):
        _config(self.home, owner_gate=True)
        mgr = goals.GoalManager(session_id="s-gate-off-pause", default_max_turns=20)
        mgr.set("write the report")
        mgr.on_owner_message("go")
        assert mgr.on_owner_message("what is the status?") == "paused"

        _config(self.home, owner_gate=False)
        assert mgr.release_stored_hold() is True
        state = goals.load_goal("s-gate-off-pause")
        assert (state.status, state.awaiting_go, state.paused_reason) == ("active", False, None)

    def test_gate_off_keeps_a_user_pause(self):
        _config(self.home, owner_gate=False)
        mgr = goals.GoalManager(session_id="s-gate-off-user", default_max_turns=20)
        mgr.set("write the report")
        mgr.pause("user-paused")

        assert mgr.release_stored_hold() is False
        assert goals.load_goal("s-gate-off-user").status == "paused"


if __name__ == "__main__":
    unittest.main()
