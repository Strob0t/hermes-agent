"""D7 (R9): on the API server one chat-completions request is exactly one agent turn."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from gateway.config import PlatformConfig
from gateway.platforms.api_server import APIServerAdapter
from hermes_cli.goals import manager as goals


def _app(adapter):
    app = web.Application()
    app["api_server_adapter"] = adapter
    app.router.add_post("/v1/chat/completions", adapter._handle_chat_completions)
    return app


class TestD7OneCompletion(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = patch.dict(os.environ, {"HERMES_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    async def _post_goal(self, sid):
        adapter = APIServerAdapter(PlatformConfig(enabled=True, extra={"key": "k7-test-key"}))
        with patch.object(adapter, "_run_agent", new_callable=AsyncMock) as run, \
                patch.object(goals, "judge_goal",
                             return_value=("continue", "the report is still missing", False, None, False)):
            run.return_value = (
                {"final_response": "step 1", "messages": [], "api_calls": 1, "session_id": sid},
                {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            )
            async with TestClient(TestServer(_app(adapter))) as cli:
                resp = await cli.post(
                    "/v1/chat/completions",
                    headers={"X-Hermes-Session-Id": sid, "Authorization": "Bearer k7-test-key"},
                    json={"model": "m", "messages": [{"role": "user", "content": "/goal write the report"}]},
                )
                assert resp.status == 200
        return run.await_count

    async def test_d7_one_request_runs_exactly_one_agent_turn(self):
        """R9: further goal turns belong to /v1/runs, so one chat-completions request is 1 turn."""
        sid = "design-d7-session"
        turns = await self._post_goal(sid)

        assert turns == 1, f"R9: one chat-completions request ran {turns} agent turns"
        assert not goals.GoalManager(session_id=sid).is_active()

    async def test_d7_inline_config_does_not_loop_the_request(self):
        """R9: the old ``goals.api_server: inline`` value no longer turns one request into a goal loop."""
        (Path(self.home) / "config.yaml").write_text(
            json.dumps({"goals": {"api_server": "inline", "max_turns": 5}}), encoding="utf-8")
        turns = await self._post_goal("design-d7-inline-session")

        assert turns == 1, f"R9: with goals.api_server=inline one request ran {turns} agent turns"
