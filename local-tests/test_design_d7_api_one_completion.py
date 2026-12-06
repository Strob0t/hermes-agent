"""D7 (R9): with ``goals.api_server: inline`` one chat-completions request is one completion."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from hermes_cli import goals

SID = "design-d7-session"


class _Adapter:
    def __init__(self):
        self.calls = []

    async def _run_agent(self, **kw):
        self.calls.append(kw)
        return dict(final_response=f"step {len(self.calls)}", messages=[], session_id=SID), {}

    async def _conversation_history_for_session(self, sid):
        return []


class TestD7OneCompletion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write("goals:\n  api_server: inline\n")
        env = patch.dict(os.environ, {"HERMES_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def test_d7_one_request_runs_exactly_one_agent_turn(self):
        """R9: further goal turns belong to /v1/runs, so one chat-completions request is 1 turn."""
        from gateway.platforms.api_server_goals import make_goal_run_agent

        adapter = _Adapter()
        run = make_goal_run_agent(adapter)
        assert run is not None
        with patch.object(goals, "judge_goal",
                          return_value=("continue", "the report is still missing", False, None, False)):
            asyncio.run(run(user_message="/goal write the report", conversation_history=[], session_id=SID))

        assert len(adapter.calls) == 1, (
            f"R9: one chat-completions request ran {len(adapter.calls)} agent turns")
