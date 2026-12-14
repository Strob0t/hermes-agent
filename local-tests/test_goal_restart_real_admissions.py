# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Goal restart ownership and the cut turn, on real SQLite admissions (no admissions stub).

A ``terminal`` row does not own the session; ``queued``/``started`` rows do. A turn boot recovery fenced
``unknown`` is settled interrupted (never replayed) before the one resume.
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
from persistence import ProfileScope
from persistence.conversation.sessions import NewSession
from persistence_assembly import open_persistence

SID = "goal-restart-real-session"
EPOCH_OLD, EPOCH_NEW = 1, 2


class _Authority:
    profile_id = "default"
    retiring = False

    def __init__(self, store):
        self.persistence = store
        self.epoch = EPOCH_NEW

    def logical_owner(self, session_id):
        return session_id

    async def resolve_unknown_as_owner(self, ref, admission_id, generation, *, notice=None):
        return self.persistence.admissions.resolve_unknown(
            epoch=self.epoch, admission_id=admission_id, generation=generation, notice=notice)


class TestGoalRestartRealAdmissions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        (home / "profiles" / "a").mkdir(parents=True)
        (home / "config.yaml").write_text(json.dumps({"goals": {"resume_on_start": True}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        scope = ProfileScope(profile_dir=home / "profiles" / "a", name="a")
        self.store = open_persistence(scope, eager=True)
        self.addCleanup(self.store.close)
        self.store.runtime.begin_epoch(instance_id="old")
        self.store.sessions.create(NewSession(session_id=SID, source="local"))
        self.runner = self._runner()
        goals.GoalManager(session_id=SID, default_max_turns=100).set("write the report")
        goals._get_session_db().state_meta.set(
            goal_restart.MARKER_PREFIX + SID,
            json.dumps({"session_id": SID, "platform": "local", "boot_id": "0" * 32,
                        "started_at": 1.0, "resumes": 0}))

    def _runner(self):
        from gateway.run import GatewayRunner

        runner = GatewayRunner.__new__(GatewayRunner)
        entry = SimpleNamespace(session_id=SID, session_key="local:1")
        runner.session_store = SimpleNamespace(lookup_by_session_id=lambda sid: entry)
        runner._is_session_running = lambda key: False
        runner.session_authority = _Authority(self.store)
        runner.queued = []

        async def _queue(session_id, platform, prompt):
            runner.queued.append(session_id)
            return True

        runner._queue_goal_restart_continuation = _queue
        return runner

    def _admit(self, request_id):
        record, _ = self.store.admissions.admit(
            epoch=EPOCH_OLD, principal_id="person", session_id=SID, request_id=request_id,
            payload={"text": request_id})
        return record

    def _statuses(self):
        return [r.status for r in self.store.admissions.list(session_id=SID, pending_only=False)]

    def _resume(self):
        return asyncio.run(goal_restart.resume_interrupted_goals("live-boot", self.runner))

    def test_terminal_row_does_not_own(self):
        row = self._admit("r1")
        claimed = self.store.admissions.claim(epoch=EPOCH_OLD, session_id=SID)
        self.store.admissions.settle(epoch=EPOCH_OLD, admission_id=row.admission_id,
                                     generation=claimed.generation, outcome="completed", result=None)
        assert self._statuses() == ["terminal"]
        assert goal_restart.session_owned(self.runner, SID) is False
        assert self._resume() == 1
        assert self.runner.queued == [SID]

    def test_queued_and_started_rows_own(self):
        self._admit("r1")
        assert goal_restart.session_owned(self.runner, SID) is True
        self.store.admissions.claim(epoch=EPOCH_OLD, session_id=SID)
        assert self._statuses() == ["started"]
        assert goal_restart.session_owned(self.runner, SID) is True
        assert self._resume() == 0
        assert self.runner.queued == []

    def test_unknown_turn_is_settled_then_resumed_once(self):
        self._admit("r1")
        self.store.admissions.claim(epoch=EPOCH_OLD, session_id=SID)
        self.store.runtime.begin_epoch(instance_id="new")
        assert self.store.admissions.recover(epoch=EPOCH_NEW) == 1
        assert self._statuses() == ["unknown"]
        with self.assertLogs("hermes_cli.goal_restart", "INFO") as logs:
            assert self._resume() == 1
        assert any("goal restart: settled unknown admission" in line for line in logs.output)
        rows = self.store.admissions.list(session_id=SID, pending_only=False)
        assert [r.status for r in rows] == ["terminal"]
        assert rows[0].outcome == "interrupted"
        assert self.runner.queued == [SID]

    def test_second_pass_queues_nothing(self):
        self.test_terminal_row_does_not_own()
        assert self._resume() == 0
        assert self.runner.queued == [SID]


if __name__ == "__main__":
    unittest.main()
