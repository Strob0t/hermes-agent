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
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from gateway.config import Platform
from gateway.run_goals import GatewayGoalsMixin


@pytest.fixture()
def home(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="api-goal-loop-") as tmp:
        monkeypatch.setenv("HERMES_HOME", tmp)
        from hermes_cli import goals

        goals._DB_CACHE.clear()
        yield tmp
        goals._DB_CACHE.clear()


def _config(home, text: str) -> None:
    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as fh:
        fh.write(text)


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


def test_inline_mode_makes_the_gateway_hook_stand_down(home):
    _config(home, "goals:\n  api_server: inline\n")
    assert _run_hook(_source(Platform.API_SERVER)).await_count == 0


def test_off_mode_keeps_the_gateway_hook_for_api_server(home):
    """Default (off): the gateway hook is the only goal loop for an api_server turn — unchanged."""
    _config(home, "goals:\n  api_server: off\n")
    assert _run_hook(_source(Platform.API_SERVER)).await_count == 1


def test_other_platforms_keep_the_gateway_hook_under_inline(home):
    """Inline only owns api_server turns; a Telegram turn still judges here."""
    _config(home, "goals:\n  api_server: inline\n")
    assert _run_hook(_source(Platform.TELEGRAM)).await_count == 1


def test_owns_turn_predicate(home):
    _config(home, "goals:\n  api_server: inline\n")
    assert GatewayGoalsMixin._inline_api_goal_owns_turn(_source(Platform.API_SERVER)) is True
    assert GatewayGoalsMixin._inline_api_goal_owns_turn(_source(Platform.TELEGRAM)) is False
    assert GatewayGoalsMixin._inline_api_goal_owns_turn(None) is False

    _config(home, "goals:\n  api_server: off\n")
    from hermes_cli import config as cfg

    with patch.object(cfg, "load_config", return_value={"goals": {"api_server": "off"}}):
        assert GatewayGoalsMixin._inline_api_goal_owns_turn(_source(Platform.API_SERVER)) is False
