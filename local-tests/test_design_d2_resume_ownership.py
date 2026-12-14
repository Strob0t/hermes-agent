# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""D2 (R6, R7): restart-resume ownership follows the claim of the session slot, not the flag."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hermes_cli import goal_restart

from hermes_cli.goals import manager as goals

SID = "design-d2-session"


def _runner(*, running: bool):
    from gateway.run import GatewayRunner

    runner = GatewayRunner.__new__(GatewayRunner)
    entry = SimpleNamespace(session_id=SID, session_key="telegram:dm:123", resume_pending=True)
    runner.session_store = SimpleNamespace(lookup_by_session_id=lambda sid: entry)
    runner._is_session_running = lambda key: running
    runner.queued = []

    async def _queue(session_id, platform, prompt):
        runner.queued.append((session_id, platform, prompt))
        return True

    runner._queue_goal_restart_continuation = _queue
    return runner


class TestD2ResumeOwnership(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        (home / "config.yaml").write_text(
            json.dumps({"goals": {"resume_on_start": True}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        goals.GoalManager(session_id=SID, default_max_turns=100).set("write the report")
        goals._get_session_db().state_meta.set(
            goal_restart.MARKER_PREFIX + SID,
            json.dumps({"session_id": SID, "platform": "telegram", "boot_id": "0" * 32,
                        "started_at": 1.0, "resumes": 0}))

    def test_d2_flag_without_a_claimed_slot_does_not_own_the_session(self):
        """R6: resume_pending=True with no running slot and no admission is not an ownership claim."""
        runner = _runner(running=False)

        assert runner._goal_restart_resume_pending(SID) is False, (
            "R6: ownership was read from the resume_pending flag, not from the session slot claim")

    def test_d2_unclaimed_flag_still_gets_exactly_one_continuation(self):
        """R6: the marker of a session whose slot nobody claimed queues exactly 1 continuation."""
        runner = _runner(running=False)

        resumed = asyncio.run(goal_restart.resume_interrupted_goals("live-boot", runner))

        assert (resumed, len(runner.queued)) == (1, 1), (
            f"R6: expected 1 continuation, got resumed={resumed} queued={len(runner.queued)}")

    def test_d2_green_running_session_gets_no_resume(self):
        """R6 companion: a session whose slot is running owns its next turn, so 0 are queued."""
        runner = _runner(running=True)

        resumed = asyncio.run(goal_restart.resume_interrupted_goals("live-boot", runner))

        assert (resumed, runner.queued) == (0, [])
