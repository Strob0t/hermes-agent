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


def test_inline_goal_honours_configured_max_turns(home):
    """goals.max_turns is the inline goal's turn budget, as it is for a gateway turn."""
    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as fh:
        fh.write("goals:\n  api_server: inline\n  max_turns: 6\n")
    adapter = FakeAdapter("step one done")
    run = _make(adapter)
    assert run is not None
    with patch.object(goals, "judge_goal", return_value=("done", "ok", False, None, False)):
        asyncio.run(run(**_kwargs("/goal write the report")))
    assert goals.load_goal(SID).max_turns == 6


def test_inline_goal_max_turns_defaults_without_config(home):
    """No goals.max_turns: the shared default, not a hard-coded one."""
    _config(home, "inline")
    adapter = FakeAdapter("step one done")
    run = _make(adapter)
    assert run is not None
    with patch.object(goals, "judge_goal", return_value=("done", "ok", False, None, False)):
        asyncio.run(run(**_kwargs("/goal write the report")))
    assert goals.load_goal(SID).max_turns == goals.DEFAULT_MAX_TURNS


def test_inline_goal_max_turns_prefers_the_runner_helper(home):
    """A runner-resolved budget (profile override) wins over the plain config read."""
    from gateway.platforms.api_server_goals import goal_max_turns
    from types import SimpleNamespace

    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as fh:
        fh.write("goals:\n  api_server: inline\n  max_turns: 6\n")
    adapter = SimpleNamespace(gateway_runner=SimpleNamespace(
        _goal_max_turns_from_config=lambda: 11))
    assert goal_max_turns(adapter) == 11
    assert goal_max_turns(None) == 6


LONG_GOAL = (
    "Create the file result.txt whose first line is the sum of the integers in numbers.txt. "
    "Work rule: in each turn do exactly one step, then end the turn with one short status line. "
    "Never do two steps in one turn, and never guess a number you have not read from the file. "
    "Check: read result.txt back and compare the first line with the sum you computed yourself. "
    "Report the sum and the file path in the last line of the final turn, and nothing else."
)


def test_inline_kickoff_carries_the_goal_text(home):
    """The ``/goal`` request text is not transcript history: a fresh goal must kick with the goal.

    ``goal_kick_prompt`` replaces the goal with ``GOAL_ALREADY_SEEN_KICK`` when the last user
    message already holds it. Passing the ``/goal ...`` request itself made every long goal look
    already-seen, so the model got the pointer and never the goal.
    """
    assert len(LONG_GOAL) >= goals._GOAL_REPASTE_MIN_CHARS
    _config(home, "inline")
    adapter = FakeAdapter("done")
    run = _make(adapter)
    with patch.object(goals, "judge_goal", return_value=("done", "ok", False, None, False)):
        asyncio.run(run(**_kwargs("/goal " + LONG_GOAL)))
    assert adapter.calls[0]["user_message"] == LONG_GOAL
    assert goals.GOAL_ALREADY_SEEN_KICK not in adapter.calls[0]["user_message"]


def test_inline_kickoff_points_back_when_history_holds_the_goal(home):
    """A goal pasted as the previous user turn still kicks with the short pointer, not a re-paste."""
    _config(home, "inline")
    adapter = FakeAdapter("done")
    run = _make(adapter)
    kw = dict(_kwargs("/goal " + LONG_GOAL),
              conversation_history=[{"role": "user", "content": LONG_GOAL},
                                    {"role": "assistant", "content": "understood"},
                                    {"role": "user", "content": LONG_GOAL}])
    with patch.object(goals, "judge_goal", return_value=("done", "ok", False, None, False)):
        asyncio.run(run(**kw))
    assert adapter.calls[0]["user_message"] == goals.GOAL_ALREADY_SEEN_KICK


def test_inline_binds_the_turn_agent_for_the_verifier(home):
    """A non-streaming request has no ``agent_ref``; the loop must still hand the turn agent on.

    Only the streaming door passes ``agent_ref=[None]``, so on ``"stream": false`` the verifier
    judge saw ``parent_agent=None`` and fell back to the LLM judge on every turn.
    """
    _config(home, "inline")
    sentinel = object()

    class RefAdapter(FakeAdapter):
        async def _run_agent(self, **kw):
            ref = kw.get("agent_ref")
            assert isinstance(ref, list) and ref, "the loop must supply an agent_ref list"
            ref[0] = sentinel
            return await super()._run_agent(**kw)

    adapter = RefAdapter("step one done", "report written")
    run = _make(adapter)
    seen: list = []

    def _evaluate(self, final, *, parent_agent=None, **kw):
        seen.append(parent_agent)
        verdict = "continue" if len(seen) == 1 else "done"
        return {"status": "active" if verdict == "continue" else "done",
                "should_continue": verdict == "continue",
                "continuation_prompt": "keep going" if verdict == "continue" else None,
                "verdict": verdict, "reason": "r", "message": "m"}

    with patch.object(goals.GoalManager, "evaluate_after_turn", _evaluate):
        asyncio.run(run(**_kwargs("/goal " + LONG_GOAL)))
    assert seen == [sentinel, sentinel]


def test_inline_keeps_a_caller_supplied_agent_ref(home):
    """The streaming door owns its list (it interrupts through it): the loop must not replace it."""
    _config(home, "inline")
    caller_ref: list = [None]
    adapter = FakeAdapter("done")
    run = _make(adapter)
    with patch.object(goals, "judge_goal", return_value=("done", "ok", False, None, False)):
        asyncio.run(run(**dict(_kwargs("/goal " + LONG_GOAL), agent_ref=caller_ref)))
    assert adapter.calls[0]["agent_ref"] is caller_ref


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
