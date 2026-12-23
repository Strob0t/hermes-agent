"""Durable /goal task snapshot and the gateway stall check (finding b6180d386f4b)."""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from gateway.run_goals import goal_loop_stalled
from hermes_cli.goals import manager as goals

SID = "goal-stall-session"


class _Runner:
    def __init__(self):
        self._send_goal_status_notice = AsyncMock()


class GoalSnapshotStallTest(unittest.TestCase):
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

    def _stall_minutes(self, minutes):
        return patch("hermes_cli.config.load_config", return_value={"gateway": {"goal_stall_timeout_minutes": minutes}})

    def _check(self, minutes):
        runner = _Runner()
        mgr = goals.GoalManager(session_id=SID)
        source = SimpleNamespace(platform="telegram")
        with self._stall_minutes(minutes):
            stalled = asyncio.run(goal_loop_stalled(runner, mgr, SimpleNamespace(session_id=SID), source))
        return stalled, runner, mgr

    def test_snapshot_survives_restart(self):
        goals.GoalManager(session_id=SID).set("write the report")
        first = goals.load_goal_task_snapshot(SID)
        assert first is not None and first.objective == "write the report" and first.status == "active"
        assert first.last_verified_progress_at > 0
        goals._DB_CACHE.clear()  # a new process re-opens the store
        again = goals.load_goal_task_snapshot(SID)
        assert again is not None and again.last_verified_progress_at == first.last_verified_progress_at

    def test_zero_timeout_takes_no_action(self):
        goals.GoalManager(session_id=SID).set("write the report")
        goals.update_goal_task_snapshot(SID, last_verified_progress_at=time.time() - 86400)
        stalled, runner, _mgr = self._check(0)
        assert stalled is False
        runner._send_goal_status_notice.assert_not_called()
        assert goals.GoalManager(session_id=SID).is_active()
        snapshot = goals.load_goal_task_snapshot(SID)
        assert snapshot is not None and snapshot.status == "active"

    def test_stale_progress_pauses_and_notifies_once(self):
        goals.GoalManager(session_id=SID).set("write the report")
        goals.update_goal_task_snapshot(SID, last_verified_progress_at=time.time() - 3600)
        stalled, runner, _mgr = self._check(15)
        assert stalled is True
        runner._send_goal_status_notice.assert_awaited_once()
        snapshot = goals.load_goal_task_snapshot(SID)
        assert snapshot is not None and snapshot.status == "stalled"
        assert not goals.GoalManager(session_id=SID).is_active()

    def test_recent_progress_is_not_a_stall(self):
        goals.GoalManager(session_id=SID).set("write the report")
        stalled, runner, _mgr = self._check(15)
        assert stalled is False
        runner._send_goal_status_notice.assert_not_called()

    def test_turn_that_waits_for_subagents_is_not_a_stall(self):
        mgr = goals.GoalManager(session_id=SID)
        mgr.set("write the report")
        goals.update_goal_task_snapshot(SID, last_verified_progress_at=time.time() - 1200)
        decision = mgr.evaluate_after_turn("a subagent still works", active_delegations=1)
        assert decision["verdict"] == "subagents"
        stalled, runner, _mgr = self._check(15)
        assert stalled is False
        runner._send_goal_status_notice.assert_not_called()
        assert goals.GoalManager(session_id=SID).is_active()


if __name__ == "__main__":
    unittest.main()
