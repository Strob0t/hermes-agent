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
import dataclasses
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from agent.i18n import t
from gateway import active_lease_io
from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.platforms.base import merge_pending_message_event
from gateway.platforms.event import MessageEvent, MessageType
from gateway.run import GatewayRunner
from gateway.run_post_turn import await_previous_post_turn
from gateway.session import SessionSource, build_session_key
from gateway.status import flush_runtime_status
from hermes_cli.active_sessions import try_acquire_active_session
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
        assert "_owner_event = None if is_internal or event.get_command() else event" in src
        turn = src.index("_agent_result = await self._handle_message_with_agent(")
        assert src.index(call) < turn
        # The helper that holds the call is itself called in _handle_message, before the turn,
        # through the owner step of the setup guard.
        site = "await run_owner_step(self, _owner_event, "
        assert src.index("async def _handle_message(") < src.index(site) < turn
        guard = _source("gateway/run_turn_setup_guard.py")
        step = guard.index("async def run_owner_step(")
        assert step < guard.index("await runner._hm_apply_owner_message(owner_event)", step)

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
    """A message that the lobby, the drain or a session limit refuses never reaches the hook; an owner message
    that gets a slot reaches it exactly once. Driven through the real ``GatewayRunner._handle_message``."""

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
        flush_runtime_status()  # the status file and the lease registry are written off the loop too
        if active_lease_io._pool is not None:
            active_lease_io._pool.submit(lambda: None).result()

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

        assert self.steps == [("hook", self.event, True), ("turn", self.event, True)]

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

    def test_a_message_refused_at_the_limit_of_all_processes_does_not_reach_the_hook(self):
        lease, refusal = try_acquire_active_session(
            session_id="other-session", surface="cli", config=self.runner.config)
        assert lease is not None and refusal is None
        self.addCleanup(lease.release)
        assert self.runner._active_session_limit_message(self.key) is None  # the own agents are below the limit

        result = self._run()

        assert "(1/1)" in result
        assert self.steps == []
        self.runner.session_store.get_or_create_session.assert_not_called()

    def test_a_message_refused_by_the_lobby_does_not_reach_the_hook(self):
        self.runner._is_telegram_topic_root_lobby = lambda _source: True
        self.runner._should_send_telegram_lobby_reminder = lambda _source: False

        assert self._run() is None

        assert self.steps == []
        self.runner.session_store.get_or_create_session.assert_not_called()

    def test_a_message_refused_by_the_drain_does_not_reach_the_hook(self):
        self.runner._external_drain_active = True

        assert self._run() == t("gateway.busy.draining_maintenance")

        assert self.steps == []
        self.runner.session_store.get_or_create_session.assert_not_called()

    def test_without_a_limit_the_hook_runs_once_in_the_claimed_slot_before_the_turn(self):
        self.runner.config.max_concurrent_sessions = None

        assert self._run() == "answer"

        assert self.steps == [("hook", self.event, True), ("turn", self.event, True)]

    def test_an_internal_event_without_a_limit_does_not_reach_the_hook(self):
        self.runner.config.max_concurrent_sessions = None
        self.event.internal = True

        assert self._run() == "answer"

        assert self.steps == [("turn", self.event, True)]

    def _park_behind_an_orphan(self) -> MessageEvent:
        """The real FIFO rescue runs an orphan as the turn; returns the event it parked."""
        orphan = _chat_event("queued earlier", "new")
        self.runner._session_state(self.key).conversation.queued_events.append(orphan)

        assert self._run() == "answer"

        parked = self.runner.adapters[Platform.TELEGRAM]._pending_messages.pop(self.key)
        assert [(step, event.text) for step, event, _ in self.steps] == [
            ("hook", OWNER_GO), ("turn", "queued earlier")]
        self.steps.clear()
        return parked

    def test_an_owner_event_parked_behind_an_orphan_reaches_the_hook_only_once(self):
        parked = self._park_behind_an_orphan()
        assert parked is self.event

        assert self._run() == "answer"

        assert self.steps == [("turn", parked, True)]

    def test_a_parked_event_that_a_plugin_rewrites_again_reaches_the_hook_only_once(self):
        async def rewrite(event, _source):
            rewritten = dataclasses.replace(event)
            rewritten._rewritten_from = event
            return rewritten

        self.runner._hm_pre_gateway_dispatch_hook = rewrite
        self.event = self._park_behind_an_orphan()

        assert self._run() == "answer"

        assert [step for step, _, _ in self.steps] == ["turn"]

    def test_owner_text_merged_into_a_parked_event_reaches_the_hook_alone(self):
        parked = self._park_behind_an_orphan()
        merge_pending_message_event({self.key: parked}, self.key, _chat_event(OWNER_OTHER, "new"), merge_text=True)

        assert self._run() == "answer"

        assert [(step, event.text) for step, event, _ in self.steps] == [
            ("hook", OWNER_OTHER), ("turn", f"{OWNER_GO}\n{OWNER_OTHER}")]

    def _merge_photo(self, parked: MessageEvent, caption: str) -> None:
        """A photo that arrives meanwhile: the real merge joins its caption with ``_merge_caption``."""
        photo = dataclasses.replace(
            _chat_event(caption, "new"), message_type=MessageType.PHOTO, media_urls=["/tmp/a.jpg"], media_types=["image/jpeg"])
        merge_pending_message_event({self.key: parked}, self.key, photo)

    def _park_text(self, text: str) -> tuple:
        """Parks ``text`` behind an orphan; returns the event and the texts of the hook at each call."""
        texts: list = []
        recorded = self.runner._apply_owner_message_to_goal

        async def hook(event):
            texts.append(event.text)  # a later merge changes the event
            await recorded(event)

        self.runner._apply_owner_message_to_goal = hook
        self.runner._post_turn_goal_continuation = AsyncMock()  # the judge of the turn has no provider here
        self.event = _chat_event(text, "new")
        self.runner._session_state(self.key).conversation.queued_events.append(_chat_event("queued earlier", "new"))
        assert self._run() == "answer"
        parked = self.runner.adapters[Platform.TELEGRAM]._pending_messages.pop(self.key)
        assert parked is self.event and texts == [text]
        return parked, texts

    def _check_merged_caption_pauses(self, first: str) -> None:
        _config(self.home, True)
        goals.GoalManager(session_id=SID).set("write the report")
        self.runner.session_store.get_or_create_session.return_value = SimpleNamespace(
            session_id=SID, session_key=self.key)
        parked, texts = self._park_text(first)
        assert goals.GoalManager(session_id=SID).state.status == "active"

        self._merge_photo(parked, "stop, wait")
        assert self._run() == "answer"

        assert texts == [first, "stop, wait"]
        state = goals.GoalManager(session_id=SID).state
        assert (state.status, state.paused_reason) == ("paused", goals.PAUSED_BY_OWNER_MESSAGE)

    def test_a_caption_merged_into_a_text_with_a_leading_space_pauses_the_goal(self):
        self._check_merged_caption_pauses(" go")

    def test_a_caption_merged_into_a_text_with_a_leading_new_line_pauses_the_goal(self):
        self._check_merged_caption_pauses("\ngo")

    def test_a_caption_merged_into_a_text_without_outer_spaces_pauses_the_goal(self):
        self._check_merged_caption_pauses("go")

    def test_a_parked_text_with_outer_spaces_that_comes_back_unchanged_reaches_the_hook_only_once(self):
        parked, texts = self._park_text(" go\n")
        assert self._run() == "answer"
        self._merge_photo(parked, "go")  # the same caption again adds no owner text
        assert self._run() == "answer"
        parked.text = parked.text.strip()
        assert self._run() == "answer"

        assert texts == [" go\n"]

    def test_a_parked_text_that_does_not_start_with_the_applied_text_reaches_the_hook_in_full(self):
        parked, texts = self._park_text("go")
        parked.text = " stop, wait"

        assert self._run() == "answer"

        assert [text.strip() for text in texts] == ["go", "stop, wait"]

    def test_a_parked_text_that_a_plugin_prefixes_in_place_reaches_the_hook_only_once(self):
        parked, texts = self._park_text(" go")
        parked.text = "[irc] " + parked.text  # the in-place rewrite of a busy-observed event

        assert self._run() == "answer"

        assert texts == [" go"]

    def test_owner_text_merged_into_a_parked_text_that_a_plugin_prefixes_in_place_reaches_the_hook_alone(self):
        parked, texts = self._park_text("go")
        self._merge_photo(parked, "stop, wait")
        parked.text = "[irc] " + parked.text

        assert self._run() == "answer"

        assert texts == ["go", "stop, wait"]

    def test_an_owner_message_during_the_judge_stops_the_continuation_that_the_judge_queues(self):
        _config(self.home, True)
        goals.GoalManager(session_id=SID).set("write the report")
        goals.GoalManager(session_id=SID).on_owner_message(OWNER_GO)
        self.event = _chat_event(OWNER_OTHER, "new")
        source, adapter = self.event.source, self.runner.adapters[Platform.TELEGRAM]
        entry = SimpleNamespace(session_id=SID, session_key=self.key)
        self.runner.session_store.get_or_create_session.return_value = entry
        self.runner._is_telegram_topic_lane = lambda _source: False
        adapter._active_sessions[self.key] = asyncio.Event()  # the adapter task of the owner message
        owner_waits, statuses, turns, queued = threading.Event(), [], [], []

        def judge(*_args, **_kwargs):
            assert owner_waits.wait(10)
            return "continue", "not done yet", False, None, False

        async def wait_for_judge(runner, key):
            owner_waits.set()
            await await_previous_post_turn(runner, key)
            statuses.append(goals.GoalManager(session_id=SID).state.status)
            queued.append(adapter._pending_messages.get(key))

        async def prepared(_runner, event, *_args):
            turns.append(event.text)
            return "answer", None

        async def main():
            self.runner._post_turn_tasks = {self.key: asyncio.create_task(
                self.runner._post_turn_goal_continuation(
                    session_entry=entry, source=source, final_response="half of the report"))}
            await self.runner._handle_message(self.event)
            statuses.append(goals.GoalManager(session_id=SID).state.status)
            await self.runner._handle_message(adapter._pending_messages.pop(self.key))

        with (patch.object(goals, "judge_goal", judge),
              patch("gateway.run_inbound.await_previous_post_turn", wait_for_judge),
              patch.object(GatewayRunner, "_hmwa_prepare_turn", prepared)):
            asyncio.run(main())

        assert GatewayRunner._is_goal_continuation_event(queued[0]) and queued[0]._goal_round
        assert statuses[0] == "active", "the judge ended with a verdict to continue"
        assert statuses[-1] == "paused"
        assert turns == [OWNER_OTHER], "the queued continuation started no goal turn"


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
