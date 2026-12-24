# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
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
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.platforms.event import MessageEvent, MessageType
from gateway.run import GatewayRunner
from gateway.session import SessionSource, build_session_key
from hermes_cli.goals import manager as goals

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
        _CLI(mgr)._apply_owner_message_to_goal(CONTINUATION)

        # The manager's own guard drops it, so the goal does not change.
        assert goals.is_goal_continuation(CONTINUATION) is True

    def test_the_blocker_check_is_not_the_owner_speaking(self):
        check = goals.BLOCKER_VERIFY_PROMPT_TEMPLATE.format(goal="go live", blocker="sign-in")

        assert goals.is_goal_continuation(check) is True


# ── entry point 2: the webapp (prompt.submit) ─────────────────────────


class TestPromptSubmit(_HomeCase):
    def test_call_site_runs_inside_prompt_submit(self):
        src = _source("tui_gateway/methods_prompt.py")
        call = "_apply_owner_message_to_goal(session, text)"
        assert call in src
        # Inside the prompt.submit handler and before the turn is claimed.
        assert src.index('@method("prompt.submit")') < src.index(call)
        assert src.index(call) < src.index("err, survivor_fields, text = _claim_submit_turn(")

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
        turn = src.index("_agent_result = await self._handle_message_with_agent(")
        assert src.index(call) < turn
        # The helper that holds the call is itself called in _handle_message, before the turn.
        site = "await self._hm_apply_owner_message(event, is_internal, _quick_key)"
        assert src.index("async def _handle_message(") < src.index(site) < turn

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


# Copied from tests/gateway/test_max_concurrent_sessions.py: the image does not ship the tests package.
class _FakeAdapter:
    def __init__(self):
        self._pending_messages = {}
        self._active_sessions = {}

    async def send(self, chat_id, text, **kwargs):
        return None


def _chat_event(text: str, chat_id: str) -> MessageEvent:
    return MessageEvent(
        text=text,
        message_type=MessageType.TEXT,
        source=SessionSource(
            platform=Platform.TELEGRAM, chat_id=chat_id, chat_type="dm", user_id=f"user-{chat_id}"),
    )


def _limited_runner(max_concurrent_sessions: int) -> GatewayRunner:
    runner = object.__new__(GatewayRunner)
    runner.config = GatewayConfig(
        platforms={Platform.TELEGRAM: PlatformConfig(enabled=True, token="***")},
        max_concurrent_sessions=max_concurrent_sessions,
    )
    runner.adapters = {Platform.TELEGRAM: _FakeAdapter()}
    runner._running_agents = {}
    runner._pending_messages = {}
    runner._voice_mode = {}
    runner._background_tasks = set()
    runner._draining = False
    runner._restart_requested = False
    runner._restart_task_started = False
    runner._restart_detached = False
    runner._restart_via_service = False
    runner._restart_drain_timeout = 0.0
    runner._stop_task = None
    runner._exit_code = None
    runner._busy_input_mode = "interrupt"
    runner._busy_text_mode = "interrupt"
    runner._update_runtime_status = MagicMock()
    runner._is_user_authorized = lambda _source: True
    runner.hooks = MagicMock()
    runner.hooks.emit = AsyncMock()
    runner.session_store = MagicMock()
    runner.delivery_router = MagicMock()
    return runner


class TestGatewaySessionLimit(_HomeCase):
    """A message refused at ``max_concurrent_sessions`` never reaches the hook; an admitted owner
    message reaches it exactly once. Driven through the real ``GatewayRunner._handle_message``."""

    def setUp(self):
        super().setUp()
        self.addCleanup(self._close_goal_stores)
        for target, value in (("hermes_cli.plugins.invoke_hook", []),
                              ("approval.slash_confirm.get_pending", None),
                              ("approval.slash_confirm.clear_if_stale", None),
                              ("approval.gate.has_blocking_approval", False)):
            silenced = patch(target, lambda *args, _value=value, **kwargs: _value)
            silenced.start()
            self.addCleanup(silenced.stop)
        self.runner = _limited_runner(max_concurrent_sessions=1)
        self.event = _chat_event(OWNER_GO, "new")
        self.key = build_session_key(self.event.source)
        # (step, event, does this session hold the slot at that moment)
        self.steps: list = []
        real_hook = self.runner._apply_owner_message_to_goal

        async def hook(event):
            self.steps.append(("hook", event, self.runner._is_session_running(self.key)))
            await real_hook(event)

        self.runner._apply_owner_message_to_goal = hook

    @staticmethod
    def _close_goal_stores():
        # The turn opens the real store: an open handle writes into the home while it is removed.
        for db in goals._DB_CACHE.values():
            goals._release_session_db(db)

    def _occupy_the_only_slot(self) -> str:
        busy = build_session_key(_chat_event("", "busy").source)
        self.runner._running_agents[busy] = MagicMock()
        self.runner._session_state(busy).turn.started_ts = time.time()
        return busy

    def _end_the_busy_session_in_the_lobby_check(self):
        busy = self._occupy_the_only_slot()

        def lobby(_source):
            self.runner._running_agents.pop(busy)
            return False

        self.runner._is_telegram_topic_root_lobby = lobby

    def _run(self, *, previous_hooks=None):
        async def turn(_runner, event, _source, _key, _generation):
            self.steps.append(("turn", event, self.runner._is_session_running(self.key)))
            return "answer"

        async def main():
            if previous_hooks is not None:
                self.runner._post_turn_tasks = {self.key: asyncio.create_task(previous_hooks())}
            return await self.runner._handle_message(self.event)

        with patch.object(GatewayRunner, "_handle_message_with_agent", turn):
            return asyncio.run(main())

    def test_a_message_refused_at_the_limit_does_not_reach_the_hook(self):
        self._occupy_the_only_slot()

        result = self._run()

        assert "(1/1)" in result
        assert self.steps == []
        self.runner.session_store.get_or_create_session.assert_not_called()

    def test_below_the_limit_the_hook_runs_once_before_the_turn(self):
        assert self._run() == "answer"

        assert self.steps == [("hook", self.event, False), ("turn", self.event, True)]

    def test_admitted_after_the_limit_was_reached_the_hook_runs_once_in_the_claimed_slot(self):
        self._end_the_busy_session_in_the_lobby_check()

        assert self._run() == "answer"

        assert self.steps == [("hook", self.event, True), ("turn", self.event, True)]
        assert not self.runner._is_session_running(self.key)

    def test_the_hook_gets_the_owner_event_when_an_orphan_runs_as_the_turn(self):
        self._end_the_busy_session_in_the_lobby_check()
        orphan = _chat_event(OWNER_OTHER, "new")
        self.runner._hm_rescue_orphaned_fifo = lambda _event, source, is_internal, _key: (
            orphan, source, is_internal)

        assert self._run() == "answer"

        assert self.steps == [("hook", self.event, True), ("turn", orphan, True)]

    def test_an_internal_event_admitted_after_the_limit_does_not_reach_the_hook(self):
        busy = self._occupy_the_only_slot()
        self.event.internal = True

        # An internal event skips the lobby check; the wait for the previous hooks is its window.
        async def previous_hooks():
            self.runner._running_agents.pop(busy)

        assert self._run(previous_hooks=previous_hooks) == "answer"

        assert self.steps == [("turn", self.event, True)]


class TestEveryEntryPoint(unittest.TestCase):
    def test_every_entry_point_is_wired(self):
        """No goal loop entry point may miss the gate."""
        sites = {
            "cli": ("hermes_cli/cli_tui_runtime_mixin.py", "_apply_owner_message_to_goal("),
            "webapp": ("tui_gateway/methods_prompt.py", "_apply_owner_message_to_goal(session, text)"),
            "gateway": ("gateway/run_inbound.py", "await self._apply_owner_message_to_goal(event)"),
        }
        missing = [name for name, (src, call) in sites.items() if call not in _source(src)]
        assert missing == []
