"""Every goal loop entry point hands ``evaluate_after_turn`` an int ``tool_calls``.

``goals.limits.idle_pause_after`` can only count a turn whose tool calls are known, so each of the
4 callers must pass the count of its own ``run_conversation`` result and never leave it unknown.
The hook of each entry point is driven for real with a fake result carrying 2 tool calls (the
manager is mocked, so the assertion is about the wiring); the call site inside the entry point
itself is pinned as source text, because driving a full CLI app, websocket server or gateway runner
is out of scope for this unit.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from hermes_cli import goals

ROOT = Path(__file__).resolve().parents[1]
SID = "goal-limits-wiring"
GOAL = "write the report"
ANSWER = "I wrote two files."

# One turn with 2 tool calls on one assistant row, anchored at this turn's user row. The rows
# before the anchor carry a tool call too, so a caller that ignores the anchor is still an int —
# but a caller that passes the WHOLE conversation would report 3 instead of 2.
TURN_RESULT = {
    "final_response": ANSWER,
    "session_id": SID,
    "messages": [
        {"role": "user", "content": "an earlier turn"},
        {"role": "assistant", "tool_calls": [{"id": "old"}]},
        {"role": "user", "content": GOAL},
        {"role": "assistant", "tool_calls": [{"id": "a"}, {"id": "b"}]},
        {"role": "tool", "content": "ok"},
        {"role": "assistant", "content": ANSWER},
    ],
    "current_turn_user_idx": 2,
}
EXPECTED_TOOL_CALLS = 2


class _HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)


def _config(home, **goal_keys) -> None:
    (home / "config.yaml").write_text(json.dumps({"goals": goal_keys}), encoding="utf-8")


def _manager_mock() -> MagicMock:
    mgr = MagicMock()
    mgr.has_goal.return_value = True
    mgr.is_active.return_value = True
    # One turn per request: a MagicMock decision is truthy and would loop forever.
    mgr.evaluate_after_turn.return_value = {
        "should_continue": False, "continuation_prompt": None, "message": "", "status": "active"}
    mgr.state = goals.GoalState(goal=GOAL)
    return mgr


def _passed_tool_calls(mgr: MagicMock) -> object:
    mgr.evaluate_after_turn.assert_called_once()
    return mgr.evaluate_after_turn.call_args.kwargs.get("tool_calls")


def _source(src: str) -> str:
    return (ROOT / src).read_text(encoding="utf-8")


# ── entry point 1: the interactive CLI ────────────────────────────────


class _CLI:
    """The real ``_maybe_continue_goal_after_turn`` of ``CLILoopsMixin`` on a stub CLI."""

    def __init__(self, mgr, result):
        self._mgr = mgr
        self._last_turn_result = result
        self.agent = None
        self.session_id = SID
        self.conversation_history = [{"role": "assistant", "content": ANSWER}]
        self._pending_input = None
        self._last_turn_interrupted = False
        self._last_turn_failed = False

    def _get_goal_manager(self):
        return self._mgr

    def _last_assistant_response_text(self):
        from hermes_cli.cli_loops_mixin import CLILoopsMixin
        return CLILoopsMixin._last_assistant_response_text(self)

    def _maybe_continue_goal_after_turn(self):
        # Resolved per call, not at class creation: without the hook the file must still collect,
        # so the red side reports each wiring test instead of one collection error.
        from hermes_cli.cli_loops_mixin import CLILoopsMixin
        return CLILoopsMixin._maybe_continue_goal_after_turn(self)


class TestCLI(_HomeCase):
    def test_call_site_reads_the_turn_result(self):
        src = _source("hermes_cli/cli_loops_mixin.py")
        assert 'count_turn_tool_calls(getattr(self, "_last_turn_result", None))' in src
        assert "tool_calls=_tool_calls" in src

    def test_the_turns_tool_calls_reach_the_manager(self):
        _config(self.home, limits={"idle_pause_after": 3})
        mgr = _manager_mock()

        _CLI(mgr, TURN_RESULT)._maybe_continue_goal_after_turn()

        assert _passed_tool_calls(mgr) == EXPECTED_TOOL_CALLS

    def test_a_turn_without_a_tool_call_is_zero_not_unknown(self):
        _config(self.home, limits={"idle_pause_after": 3})
        mgr = _manager_mock()
        result = dict(TURN_RESULT, messages=[
            {"role": "user", "content": GOAL}, {"role": "assistant", "content": ANSWER}],
            current_turn_user_idx=0)

        _CLI(mgr, result)._maybe_continue_goal_after_turn()

        assert _passed_tool_calls(mgr) == 0


# ── entry point 2: the webapp (prompt.submit) ─────────────────────────


class TestPromptSubmit(_HomeCase):
    def test_call_site_reads_the_turn_result(self):
        src = _source("tui_gateway/prompt_turn.py")
        assert "tool_calls=count_turn_tool_calls(result)" in src

    def _drive(self, mgr, result) -> None:
        """``_goal_followup_after_turn`` on a stub session.

        The mocked manager reports an empty ``message``, so the hook never reaches ``_emit`` — a
        server.py global that only exists after ``bind_module``. The compression-recovery planner
        and the success gate are stubbed for the same reason.
        """
        from tui_gateway import prompt_turn

        session = {"session_key": SID, "agent": None}
        with (patch.object(prompt_turn, "_active_goal_manager", return_value=mgr),
              patch.object(prompt_turn, "_is_successful_goal_turn", return_value=True),
              patch.object(prompt_turn, "_plan_goal_compression_recovery", return_value=(None, None))):
            prompt_turn._goal_followup_after_turn(SID, session, result, "complete", ANSWER)

    def test_the_turns_tool_calls_reach_the_manager(self):
        _config(self.home, limits={"idle_pause_after": 3})
        mgr = _manager_mock()

        self._drive(mgr, TURN_RESULT)

        assert _passed_tool_calls(mgr) == EXPECTED_TOOL_CALLS

    def test_a_turn_without_a_tool_call_is_zero_not_unknown(self):
        _config(self.home, limits={"idle_pause_after": 3})
        mgr = _manager_mock()
        result = dict(TURN_RESULT, messages=[
            {"role": "user", "content": GOAL}, {"role": "assistant", "content": ANSWER}],
            current_turn_user_idx=0)

        self._drive(mgr, result)

        assert _passed_tool_calls(mgr) == 0


# ── entry point 3: the gateway post-turn hook ─────────────────────────


class _Source:
    platform = None
    chat_id = "chat"
    message_id = None


class _Runner:
    """The real ``_post_turn_goal_continuation`` of ``GatewayGoalsMixin`` on a stub runner."""

    def __init__(self, mgr):
        self._mgr = mgr

    async def _post_turn_manager(self, session_entry, label, module, load):
        return self._mgr

    def _inline_api_goal_owns_turn(self, source):
        return False

    def _turn_agent_for_source(self, source):
        return None

    async def _run_in_executor_with_context(self, func, *args):
        return func(*args)

    async def _post_turn_goal_continuation(self, **kw):
        # Resolved per call; see _CLI above.
        from gateway.run_goals import GatewayGoalsMixin
        return await GatewayGoalsMixin._post_turn_goal_continuation(self, **kw)


class TestGatewayPostTurn(_HomeCase):
    def test_call_site_forwards_the_result_envelope(self):
        src = _source("gateway/run_goals.py")
        assert '{"agent_result": agent_result, "turn_agent": turn_agent}' in src
        assert "count_turn_tool_calls(agent_result)" in src
        assert "tool_calls=_tool_calls" in src

    def test_the_turns_tool_calls_reach_the_manager(self):
        _config(self.home, limits={"idle_pause_after": 3})
        mgr = _manager_mock()

        asyncio.run(_Runner(mgr)._post_turn_goal_continuation(
            session_entry=MagicMock(session_id=SID), source=None, final_response=ANSWER,
            agent_result=TURN_RESULT))

        assert _passed_tool_calls(mgr) == EXPECTED_TOOL_CALLS

    def test_a_turn_without_a_tool_call_is_zero_not_unknown(self):
        _config(self.home, limits={"idle_pause_after": 3})
        mgr = _manager_mock()
        result = dict(TURN_RESULT, messages=[
            {"role": "user", "content": GOAL}, {"role": "assistant", "content": ANSWER}],
            current_turn_user_idx=0)

        asyncio.run(_Runner(mgr)._post_turn_goal_continuation(
            session_entry=MagicMock(session_id=SID), source=None, final_response=ANSWER,
            agent_result=result))

        assert _passed_tool_calls(mgr) == 0


# ── entry point 4: the api_server inline loop ─────────────────────────


class _Adapter:
    def __init__(self, *results):
        self.calls = []
        self._results = [(r, {}) for r in results]

    async def _run_agent(self, **kw):
        self.calls.append(kw)
        return self._results.pop(0)

    async def _conversation_history_for_session(self, sid):
        return []


class TestApiServerInline(_HomeCase):
    def test_call_site_reads_the_turn_result(self):
        src = _source("gateway/platforms/api_server_goals.py")
        assert "goals.count_turn_tool_calls(result)" in src
        assert "tool_calls=_tool_calls" in src

    def _runner(self, home, adapter):
        _config(home, api_server="inline", limits={"idle_pause_after": 3})
        from gateway.platforms.api_server_goals import make_goal_run_agent

        run = make_goal_run_agent(adapter)
        assert run is not None
        return run

    def test_the_turns_tool_calls_reach_the_manager(self):
        adapter = _Adapter(TURN_RESULT)
        run = self._runner(self.home, adapter)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert _passed_tool_calls(mgr) == EXPECTED_TOOL_CALLS

    def test_a_turn_without_a_tool_call_is_zero_not_unknown(self):
        result = dict(TURN_RESULT, messages=[
            {"role": "user", "content": GOAL}, {"role": "assistant", "content": ANSWER}],
            current_turn_user_idx=0)
        adapter = _Adapter(result)
        run = self._runner(self.home, adapter)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert _passed_tool_calls(mgr) == 0


class TestEveryEntryPoint(unittest.TestCase):
    def test_every_entry_point_passes_tool_calls(self):
        """No goal loop entry point may leave the tool-call count unknown."""
        sites = {
            "cli": ("hermes_cli/cli_loops_mixin.py", "tool_calls=_tool_calls"),
            "webapp": ("tui_gateway/prompt_turn.py", "tool_calls=count_turn_tool_calls(result)"),
            "gateway": ("gateway/run_goals.py", "tool_calls=_tool_calls"),
            "api_server": ("gateway/platforms/api_server_goals.py", "tool_calls=_tool_calls"),
        }
        missing = [name for name, (src, call) in sites.items() if call not in _source(src)]
        assert missing == []
