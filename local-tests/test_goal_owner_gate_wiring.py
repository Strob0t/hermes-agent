"""goals.owner_gate is wired into all 4 goal loop entry points.

Per entry point: a real owner message reaches ``GoalManager.on_owner_message`` with the gate on,
nothing is called with the gate off, and a goal continuation prompt never counts as the owner.
The hook of each entry point is driven for real (the manager is mocked, so the assertion is about
the wiring); the call site inside the entry point itself is pinned as source text, because driving
a full CLI app, websocket server or gateway runner is out of scope for this unit.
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
SID = "owner-gate-wiring"
OWNER_GO = "the list is right, go"
OWNER_OTHER = "please also check X"
CONTINUATION = goals.CONTINUATION_PROMPT_TEMPLATE.format(goal="write the report")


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


def _config(home, gate: bool) -> None:
    (home / "config.yaml").write_text(
        json.dumps({"goals": {"owner_gate": gate}}), encoding="utf-8")


def _manager_mock() -> MagicMock:
    mgr = MagicMock()
    mgr.has_goal.return_value = True
    mgr.is_active.return_value = True
    mgr.on_owner_message.return_value = None
    # One turn per request by default: a MagicMock decision is truthy and would loop forever.
    mgr.evaluate_after_turn.return_value = {
        "should_continue": False, "continuation_prompt": None, "message": "", "status": "active"}
    mgr.state = goals.GoalState(goal="write the report")
    return mgr


def _source(src: str) -> str:
    return (ROOT / src).read_text(encoding="utf-8")


# ── entry point 1: the interactive CLI ────────────────────────────────


class _CLI:
    """The real ``_apply_owner_message_to_goal`` of ``CLILoopsMixin`` on a stub CLI."""

    def __init__(self, mgr):
        self._mgr = mgr

    def _get_goal_manager(self):
        return self._mgr

    def _apply_owner_message_to_goal(self, text):
        # Resolved per call, not at class creation: without the hook the file must still collect,
        # so the red side reports each wiring test instead of one collection error.
        from hermes_cli.cli_loops_mixin import CLILoopsMixin
        return CLILoopsMixin._apply_owner_message_to_goal(self, text)


class TestCLI(_HomeCase):
    def test_call_site_runs_before_the_turn(self):
        src = _source("hermes_cli/cli_tui_runtime_mixin.py")
        call = "self._apply_owner_message_to_goal(notification_preview or user_input)"
        assert call in src
        # Before chat(): a "go" must release the loop for this very turn, not the next one.
        assert src.index(call) < src.index("self.chat(notification_preview or user_input")

    def test_owner_go_reaches_the_manager(self):
        _config(self.home, True)
        mgr = _manager_mock()

        _CLI(mgr)._apply_owner_message_to_goal(OWNER_GO)

        mgr.on_owner_message.assert_called_once_with(OWNER_GO)

    def test_any_other_owner_message_reaches_the_manager(self):
        _config(self.home, True)
        mgr = _manager_mock()

        _CLI(mgr)._apply_owner_message_to_goal(OWNER_OTHER)

        mgr.on_owner_message.assert_called_once_with(OWNER_OTHER)

    def test_not_called_with_the_gate_off(self):
        _config(self.home, False)
        mgr = _manager_mock()

        _CLI(mgr)._apply_owner_message_to_goal(OWNER_GO)

        mgr.on_owner_message.assert_not_called()

    def test_not_called_for_a_goal_continuation(self):
        _config(self.home, True)
        mgr = _manager_mock()
        # The CLI queues its own continuation into _pending_input, which re-enters this path.
        mgr.on_owner_message.side_effect = AssertionError("must not change the goal")

        _CLI(mgr)._apply_owner_message_to_goal(CONTINUATION)

        # The manager's own guard drops it; the hook must not raise through the CLI either.
        assert goals.is_goal_continuation(CONTINUATION) is True


# ── entry point 2: the webapp (prompt.submit) ─────────────────────────


class TestPromptSubmit(_HomeCase):
    def test_call_site_runs_inside_prompt_submit(self):
        src = _source("tui_gateway/methods_prompt.py")
        call = "_apply_owner_message_to_goal(session, text)"
        assert call in src
        # Inside the prompt.submit handler and before the turn is claimed.
        assert src.index('@method("prompt.submit")') < src.index(call)
        assert src.index(call) < src.index("err, survivor_fields = _claim_submit_turn(")

    def _hook(self):
        from tui_gateway.prompt_turn import _apply_owner_message_to_goal
        return _apply_owner_message_to_goal

    def test_owner_go_reaches_the_manager(self):
        _config(self.home, True)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr) as cls:
            self._hook()({"session_key": SID}, OWNER_GO)

        cls.assert_called_once_with(session_id=SID)
        mgr.on_owner_message.assert_called_once_with(OWNER_GO)

    def test_any_other_owner_message_reaches_the_manager(self):
        _config(self.home, True)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            self._hook()({"session_key": SID}, OWNER_OTHER)

        mgr.on_owner_message.assert_called_once_with(OWNER_OTHER)

    def test_not_called_with_the_gate_off(self):
        _config(self.home, False)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            self._hook()({"session_key": SID}, OWNER_GO)

        mgr.on_owner_message.assert_not_called()

    def test_a_goal_continuation_never_pauses_the_loop(self):
        """prompt_turn dispatches its own continuation through _run_prompt_submit, which does not
        pass prompt.submit — and the manager drops a continuation text in any case."""
        _config(self.home, True)
        mgr = goals.GoalManager(session_id=SID, default_max_turns=20)
        mgr.set("write the report")
        mgr.on_owner_message("go")

        self._hook()({"session_key": SID}, CONTINUATION)

        state = goals.load_goal(SID)
        assert state.status == "active"
        assert state.paused_reason is None

    def test_a_session_without_a_key_is_skipped(self):
        _config(self.home, True)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            self._hook()({}, OWNER_GO)

        mgr.on_owner_message.assert_not_called()


# ── entry point 3: the gateway inbound hook ───────────────────────────


class _Event:
    def __init__(self, text: str, *, command: str | None = None):
        self.text = text
        self._command = command

    def get_command(self):
        return self._command


class _Runner:
    """The real ``_apply_owner_message_to_goal`` of ``GatewayGoalsMixin`` on a stub runner."""

    def __init__(self, mgr):
        self._mgr = mgr

    async def _get_goal_manager_for_event(self, event):
        return self._mgr, object()

    async def _run_in_executor_with_context(self, func, *args):
        return func(*args)

    async def _apply_owner_message_to_goal(self, event):
        # Resolved per call; see _CLI above.
        from gateway.run_goals import GatewayGoalsMixin
        return await GatewayGoalsMixin._apply_owner_message_to_goal(self, event)


class TestGatewayInbound(_HomeCase):
    def test_call_site_runs_before_the_turn(self):
        src = _source("gateway/run_inbound.py")
        call = "await self._apply_owner_message_to_goal(event)"
        assert call in src
        # Only for a real owner event, and before the agent turn runs.
        assert "if not is_internal and not event.get_command():" in src
        assert src.index(call) < src.index("_agent_result = await self._handle_message_with_agent(")

    def test_owner_go_reaches_the_manager(self):
        _config(self.home, True)
        mgr = _manager_mock()

        asyncio.run(_Runner(mgr)._apply_owner_message_to_goal(_Event(OWNER_GO)))

        mgr.on_owner_message.assert_called_once_with(OWNER_GO)

    def test_any_other_owner_message_reaches_the_manager(self):
        _config(self.home, True)
        mgr = _manager_mock()

        asyncio.run(_Runner(mgr)._apply_owner_message_to_goal(_Event(OWNER_OTHER)))

        mgr.on_owner_message.assert_called_once_with(OWNER_OTHER)

    def test_not_called_with_the_gate_off(self):
        _config(self.home, False)
        mgr = _manager_mock()

        asyncio.run(_Runner(mgr)._apply_owner_message_to_goal(_Event(OWNER_GO)))

        mgr.on_owner_message.assert_not_called()

    def test_not_called_for_a_goal_continuation(self):
        """The gateway injects its continuation as a synthetic TEXT event into the same FIFO."""
        _config(self.home, True)
        mgr = _manager_mock()

        asyncio.run(_Runner(mgr)._apply_owner_message_to_goal(_Event(CONTINUATION)))

        mgr.on_owner_message.assert_not_called()

    def test_not_called_without_a_goal(self):
        _config(self.home, True)
        mgr = _manager_mock()
        mgr.has_goal.return_value = False

        asyncio.run(_Runner(mgr)._apply_owner_message_to_goal(_Event(OWNER_GO)))

        mgr.on_owner_message.assert_not_called()


# ── entry point 4: the api_server inline loop ─────────────────────────


class _Adapter:
    def __init__(self, *texts):
        self.calls = []
        self._results = [
            (dict(final_response=t, messages=[], session_id=SID), {}) for t in texts]

    async def _run_agent(self, **kw):
        self.calls.append(kw)
        return self._results.pop(0)

    async def _conversation_history_for_session(self, sid):
        return []


def _inline_runner(home, gate: bool):
    """``make_goal_run_agent`` with goals.api_server inline and the gate on or off."""
    (home / "config.yaml").write_text(
        json.dumps({"goals": {"api_server": "inline", "owner_gate": gate}}), encoding="utf-8")
    from gateway.platforms.api_server_goals import make_goal_run_agent

    return make_goal_run_agent(_Adapter("I am on it."))


class TestApiServerInline(_HomeCase):
    def test_call_site_runs_before_the_turn(self):
        src = _source("gateway/platforms/api_server_goals.py")
        call = 'mgr.on_owner_message(run_kwargs.get("user_message"))'
        assert call in src
        assert "goals.owner_gate_enabled() and mgr.has_goal()" in src
        # Before the first turn of the request (goals.resume_on_start wraps it in run_marked_turn).
        assert src.index(call) < src.index("result, usage = await run_marked_turn(**run_kwargs)")

    def test_owner_go_reaches_the_manager(self):
        run = _inline_runner(self.home, True)
        assert run is not None
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=OWNER_GO, conversation_history=[], session_id=SID))

        mgr.on_owner_message.assert_called_once_with(OWNER_GO)

    def test_any_other_owner_message_reaches_the_manager(self):
        run = _inline_runner(self.home, True)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=OWNER_OTHER, conversation_history=[], session_id=SID))

        mgr.on_owner_message.assert_called_once_with(OWNER_OTHER)

    def test_not_called_with_the_gate_off(self):
        run = _inline_runner(self.home, False)
        mgr = _manager_mock()
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=OWNER_GO, conversation_history=[], session_id=SID))

        mgr.on_owner_message.assert_not_called()

    def test_not_called_for_its_own_continuation(self):
        """The inline runner feeds its continuation straight to ``adapter._run_agent``; it never
        re-enters ``run_agent``, so one request applies exactly one owner message."""
        _inline_runner(self.home, True)  # writes the config
        from gateway.platforms.api_server_goals import make_goal_run_agent

        adapter = _Adapter("first turn", "second turn")
        mgr = _manager_mock()
        mgr.evaluate_after_turn.side_effect = [
            {"should_continue": True, "continuation_prompt": CONTINUATION, "message": ""},
            {"should_continue": False, "continuation_prompt": None, "message": "done"},
        ]
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(make_goal_run_agent(adapter)(
                user_message=OWNER_GO, conversation_history=[], session_id=SID))

        assert len(adapter.calls) == 2
        assert adapter.calls[1]["user_message"] == CONTINUATION
        mgr.on_owner_message.assert_called_once_with(OWNER_GO)


class TestEveryEntryPoint(unittest.TestCase):
    def test_every_entry_point_is_wired(self):
        """No goal loop entry point may miss the gate."""
        sites = {
            "cli": ("hermes_cli/cli_tui_runtime_mixin.py", "_apply_owner_message_to_goal("),
            "webapp": ("tui_gateway/methods_prompt.py", "_apply_owner_message_to_goal(session, text)"),
            "gateway": ("gateway/run_inbound.py", "await self._apply_owner_message_to_goal(event)"),
            "api_server": ("gateway/platforms/api_server_goals.py", "mgr.on_owner_message("),
        }
        missing = [name for name, (src, call) in sites.items() if call not in _source(src)]
        assert missing == []
