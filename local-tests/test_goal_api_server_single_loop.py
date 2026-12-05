"""D3: one goal loop per api_server turn.

With ``goals.api_server: inline`` an api_server turn is driven by the inline runner inside the HTTP
request (gateway/platforms/api_server_goals.py) AND still passes through the gateway inbound
pipeline, whose post-turn hook (gateway/run_goals.py) judges too. Both judging the same turn means
two aux-LLM calls, two ``turns_used`` increments and two competing continuations for one goal, so
the gateway hook stands down while the inline runner is active.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from gateway.config import Platform
from gateway.run_goals import GatewayGoalsMixin


def _source(platform):
    return SimpleNamespace(platform=platform, chat_id="c1", user_id="u1")


def _run_hook(source):
    """Run the gateway goal hook far enough to see whether it builds a manager (i.e. judges)."""
    runner = GatewayGoalsMixin()
    runner._goal_max_turns_from_config = lambda: 20
    runner._post_turn_manager = AsyncMock(return_value=None)
    asyncio.run(runner._post_turn_goal_continuation(
        session_entry=SimpleNamespace(session_id="s1"), source=source,
        final_response="the worker's claim"))
    return runner._post_turn_manager


class ApiServerSingleLoopTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="api-goal-loop-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        from hermes_cli import goals

        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def _config(self, text: str) -> None:
        with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_inline_mode_makes_the_gateway_hook_stand_down(self):
        self._config("goals:\n  api_server: inline\n")
        self.assertEqual(_run_hook(_source(Platform.API_SERVER)).await_count, 0)

    def test_off_mode_keeps_the_gateway_hook_for_api_server(self):
        """Default (off): the gateway hook is the only goal loop for an api_server turn — unchanged."""
        self._config("goals:\n  api_server: off\n")
        self.assertEqual(_run_hook(_source(Platform.API_SERVER)).await_count, 1)

    def test_other_platforms_keep_the_gateway_hook_under_inline(self):
        """Inline only owns api_server turns; a Telegram turn still judges here."""
        self._config("goals:\n  api_server: inline\n")
        self.assertEqual(_run_hook(_source(Platform.TELEGRAM)).await_count, 1)

    def test_owns_turn_predicate(self):
        self._config("goals:\n  api_server: inline\n")
        self.assertIs(GatewayGoalsMixin._inline_api_goal_owns_turn(_source(Platform.API_SERVER)), True)
        self.assertIs(GatewayGoalsMixin._inline_api_goal_owns_turn(_source(Platform.TELEGRAM)), False)
        self.assertIs(GatewayGoalsMixin._inline_api_goal_owns_turn(None), False)

        self._config("goals:\n  api_server: off\n")
        from hermes_cli import config as cfg

        with patch.object(cfg, "load_config", return_value={"goals": {"api_server": "off"}}):
            self.assertIs(
                GatewayGoalsMixin._inline_api_goal_owns_turn(_source(Platform.API_SERVER)), False)


if __name__ == "__main__":
    unittest.main()
