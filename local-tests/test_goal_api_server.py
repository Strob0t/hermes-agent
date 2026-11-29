"""P3: /goal over the OpenAI-compatible API server (goals.api_server: inline). Off keeps the old route.

Runs without aiohttp: the goal runner is driven with a fake adapter, the route wiring is read as text.
"""
import asyncio
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from hermes_cli import goals

SID = "api-goal-session"
ROUTES = Path(__file__).resolve().parents[1] / "gateway" / "platforms" / "api_server_openai_routes.py"


class FakeAdapter:
    def __init__(self, *texts):
        self.calls = []
        self._results = [(dict(final_response=t, messages=[], session_id=SID), {}) for t in texts]

    async def _run_agent(self, **kw):
        self.calls.append(kw)
        return self._results.pop(0)

    async def _conversation_history_for_session(self, sid):
        return []


@pytest.fixture()
def home(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="api-goal-") as tmp:
        monkeypatch.setenv("HERMES_HOME", tmp)
        goals._DB_CACHE.clear()
        yield tmp
        goals._DB_CACHE.clear()


def _config(home, mode):
    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as fh:
        fh.write(f"goals:\n  api_server: {mode}\n")


def _make(adapter):
    from gateway.platforms.api_server_goals import make_goal_run_agent

    return make_goal_run_agent(adapter)


def _kwargs(text):
    return {"user_message": text, "conversation_history": [], "session_id": SID}


def test_route_wiring_uses_goal_runner():
    src = ROUTES.read_text(encoding="utf-8")
    assert "make_goal_run_agent(self)" in src
    assert "run_agent=goal_run_agent" in src
    assert "(goal_run_agent or self._run_agent)" in src


def test_default_off_returns_no_runner(home):
    _config(home, "off")
    assert _make(FakeAdapter()) is None


def test_inline_sets_goal_and_continues_until_judge_done(home):
    _config(home, "inline")
    adapter = FakeAdapter("step one done", "report written")
    run = _make(adapter)
    assert run is not None
    verdicts = [("continue", "the report file is still missing", False, None, False),
                ("done", "report exists", False, None, False)]
    with patch.object(goals, "judge_goal", side_effect=verdicts):
        result, _usage = asyncio.run(run(**_kwargs("/goal write the report")))
    assert len(adapter.calls) == 2
    assert adapter.calls[0]["user_message"] == "write the report"
    assert "Continuing toward your standing goal" in adapter.calls[1]["user_message"]
    text = result["final_response"]
    assert "Goal set" in text and "Goal achieved" in text and "report written" in text
    assert result["goal_turns"] == 2
    assert goals.load_goal(SID).status == "done"


def test_inline_status_command_runs_no_turn(home):
    _config(home, "inline")
    adapter = FakeAdapter()
    run = _make(adapter)
    assert run is not None
    result, _usage = asyncio.run(run(**_kwargs("/goal status")))
    assert adapter.calls == []
    assert result["goal_command"] is True
    assert result["final_response"]


def test_inline_without_goal_runs_one_plain_turn(home):
    _config(home, "inline")
    adapter = FakeAdapter("plain answer")
    run = _make(adapter)
    assert run is not None
    kw = _kwargs("hello there")
    result, _usage = asyncio.run(run(**kw))
    assert adapter.calls == [kw]
    assert result["final_response"] == "plain answer"
    assert goals.load_goal(SID) is None
