# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""A session that holds an admission (e.g. a lost turn fenced ``unknown``) gets no goal-restart resume.

Without this, the resume admits a second row behind the ``unknown`` one and the FIFO drain pauses the
session with ``unknown_execution`` (``SessionAuthority._claim_next``).
"""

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

SID = "goal-restart-owner-session"


class _Admissions:
    def __init__(self, held):
        self.held = held

    def has_pending(self, session_ids=(), statuses=None):
        return self.held


def _runner(*, held: bool, running: bool = False):
    from gateway.run import GatewayRunner

    runner = GatewayRunner.__new__(GatewayRunner)
    entry = SimpleNamespace(session_id=SID, session_key="local:1")
    runner.session_store = SimpleNamespace(lookup_by_session_id=lambda sid: entry)
    runner._is_session_running = lambda key: running
    authority = SimpleNamespace(
        persistence=SimpleNamespace(admissions=_Admissions(held), bindings=SimpleNamespace(lineage_owner=lambda s: s)),
        logical_owner=lambda s: s)
    runner.session_authority = authority
    runner.queued = []

    async def _queue(session_id, platform, prompt):
        runner.queued.append(session_id)
        return True

    runner._queue_goal_restart_continuation = _queue
    return runner


class TestGoalRestartAdmissionOwner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        (home / "config.yaml").write_text(json.dumps({"goals": {"resume_on_start": True}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        goals.GoalManager(session_id=SID, default_max_turns=100).set("write the report")
        goals._get_session_db().state_meta.set(
            goal_restart.MARKER_PREFIX + SID,
            json.dumps({"session_id": SID, "platform": "local", "boot_id": "0" * 32,
                        "started_at": 1.0, "resumes": 0}))

    def test_held_admission_blocks_the_resume(self):
        runner = _runner(held=True)
        assert runner._goal_restart_resume_pending(SID) is True
        assert asyncio.run(goal_restart.resume_interrupted_goals("live-boot", runner)) == 0
        assert runner.queued == []

    def test_no_admission_and_no_slot_resumes_once(self):
        runner = _runner(held=False)
        assert runner._goal_restart_resume_pending(SID) is False
        assert asyncio.run(goal_restart.resume_interrupted_goals("live-boot", runner)) == 1
        assert runner.queued == [SID]
