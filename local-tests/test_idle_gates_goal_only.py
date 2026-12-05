"""gateway/run_idle_gates.py on temp profiles: only an active goal -> all gates false; due loop, active
heartbeat -> own gate true; store missing or probe error -> true (fail-open)."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from unittest.mock import patch

_HOME = tempfile.mkdtemp(prefix="hermes-home-")
_ENV = patch.dict(os.environ, {"HERMES_HOME": _HOME})


def setUpModule():
    _ENV.start()


def tearDownModule():
    _ENV.stop()


def _profile():
    home = Path(tempfile.mkdtemp(prefix="hermes-profile-"))
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    return home, set_hermes_home_override, reset_hermes_home_override


class IdleGateTest(unittest.TestCase):
    def setUp(self):
        from gateway import run_idle_gates
        self.gates = run_idle_gates
        self.home, self.set_home, self.reset_home = _profile()
        self.sid = "gate-test-%d" % time.time_ns()

    def in_profile(self, fn):
        token = self.set_home(str(self.home))
        try:
            return fn()
        finally:
            self.reset_home(token)

    def set_goal(self):
        from hermes_cli.goals import GoalManager
        self.in_profile(lambda: GoalManager(session_id=self.sid).set("write a file"))

    def all_gates(self):
        g = self.gates
        return (g.profile_has_active_heartbeat(self.home), g.profile_has_active_loop(self.home),
                g.profile_has_pending_handoff(self.home))

    def test_goal_only_is_empty(self):
        self.set_goal()
        self.assertEqual(self.all_gates(), (False, False, False))

    def test_due_loop_is_not_empty(self):
        from hermes_cli.loops import LoopManager
        self.set_goal()
        self.in_profile(lambda: LoopManager(session_id=self.sid).set("tick", interval_seconds=60))
        self.assertEqual(self.all_gates(), (False, True, False))

    def test_active_heartbeat_is_not_empty(self):
        from hermes_cli.heartbeat import HeartbeatManager
        self.set_goal()
        self.in_profile(lambda: HeartbeatManager(session_id=self.sid).set("beat", interval_seconds=3600))
        self.assertEqual(self.all_gates(), (True, False, False))

    def test_store_missing_is_not_empty(self):
        with patch("gateway.run_idle_gates._profile_session_db_probe", return_value=None):
            self.assertEqual(self.all_gates(), (True, True, True))

    def test_probe_error_is_not_empty(self):
        def boom(_db):
            raise RuntimeError("probe failed")
        self.assertTrue(self.gates._gate(self.home, boom))


if __name__ == "__main__":
    unittest.main()
