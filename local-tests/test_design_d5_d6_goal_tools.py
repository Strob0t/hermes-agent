# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""D5 (R8) and D6: the goal_set tool takes its turn budget from config and does not re-arm the gate."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

SID = "design-d5-session"


class _Home(unittest.TestCase):
    def _setup_home(self, **goals_cfg):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        cfg = {"agent_tools": True, "multi": True, **goals_cfg}
        (home / "config.yaml").write_text(json.dumps({"goals": cfg}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)


def _goal_set(text: str = "write the changelog") -> str:
    from tools import goal_tools

    return goal_tools.goal_set([{"id": "a", "text": text, "check": "test -s CHANGELOG.md"}], session_id=SID)


class TestD5Budget(_Home):
    def test_d5_goal_set_uses_the_configured_max_turns(self):
        """R8: one source per config value: goals.max_turns 50 is the budget of a goal_set goal."""
        self._setup_home(max_turns=50)

        _goal_set()

        assert goals.load_goal(SID).max_turns == 50, (
            f"R8: goal_set stored max_turns={goals.load_goal(SID).max_turns}, config says 50")


class TestD6Rescope(_Home):
    def test_d6_rescope_keeps_a_released_goal_active(self):
        """A re-scope of a released goal must not wait for the owner "go" again."""
        self._setup_home(owner_gate=True)
        _goal_set()
        assert goals.GoalManager(session_id=SID).on_owner_message("go") == "go"
        assert goals.load_goal(SID).status == "active"

        _goal_set("write the changelog and the release notes")

        state = goals.load_goal(SID)
        assert (state.status, state.awaiting_go) == ("active", False), (
            f"re-scope re-armed the gate: status={state.status} awaiting_go={state.awaiting_go}")

    def test_d6_green_first_goal_set_arms_the_gate(self):
        """Companion: the first goal_set still waits for the owner "go"."""
        self._setup_home(owner_gate=True)

        _goal_set()

        state = goals.load_goal(SID)
        assert (state.status, state.awaiting_go) == ("paused", True)


class TestOneBudgetReader(_Home):
    def test_gateway_and_goal_tool_read_the_same_budget(self):
        """R8: the gateway budget and the goal_set budget come from the one config value."""
        from gateway.run import GatewayRunner

        self._setup_home(max_turns=50)
        runner = object.__new__(GatewayRunner)
        runner.config = {"goals": {"max_turns": 7}}

        _goal_set()

        assert runner._goal_max_turns_from_config() == goals.load_goal(SID).max_turns == 50
