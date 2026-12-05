"""Every goal loop caller sends the ``continuation_prompt`` as the next turn's user message.

``evaluate_after_turn`` names the still-open goal items in its ``continuation_prompt`` (r2/r3/r6).
That text only reaches the model if the caller feeds it back as the next turn's USER message, so a
caller that judged correctly but dropped the prompt would run the loop on the goal text alone and
never tell the model which item is still open.

Each of the 4 callers is driven for real with a manager mock whose decision continues once and
carries a prompt naming the open item. The assertion is the delivery: the exact prompt text lands
in that caller's own next-turn channel (CLI ``_pending_input``, the webapp follow-up dispatch, the
gateway adapter FIFO, the api_server inline ``user_message``). Driving a full CLI app, websocket
server or gateway runner is out of scope for this unit, so the call site itself is pinned as source
text next to each behavior test.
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
SID = "goal-items-continuation"
GOAL = "write the report"
ANSWER = "I wrote the intro."
# What evaluate_after_turn returns: the open item named, as r2/r3/r6 build it.
CONT_PROMPT = "Still open: item 2 (add the numbers). Continue with it."

TURN_RESULT = {
    "final_response": ANSWER,
    "session_id": SID,
    "messages": [
        {"role": "user", "content": GOAL},
        {"role": "assistant", "content": ANSWER},
    ],
    "current_turn_user_idx": 0,
}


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


def _manager_mock(*, prompt: str | None = CONT_PROMPT, should_continue: bool = True) -> MagicMock:
    mgr = MagicMock()
    mgr.has_goal.return_value = True
    mgr.is_active.return_value = True
    # One continuation per request: a MagicMock decision is truthy and would loop forever.
    mgr.evaluate_after_turn.return_value = {
        "should_continue": should_continue, "continuation_prompt": prompt,
        "message": "", "status": "active"}
    mgr.state = goals.GoalState(goal=GOAL)
    return mgr


def _source(src: str) -> str:
    return (ROOT / src).read_text(encoding="utf-8")


# ── caller 1: the interactive CLI ─────────────────────────────────────


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _CLI:
    """The real ``_maybe_continue_goal_after_turn`` of ``CLILoopsMixin`` on a stub CLI."""

    def __init__(self, mgr):
        self._mgr = mgr
        self._last_turn_result = TURN_RESULT
        self.agent = None
        self.session_id = SID
        self.conversation_history = [{"role": "assistant", "content": ANSWER}]
        self._pending_input = _Queue()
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
    def test_call_site_queues_the_continuation_prompt(self):
        src = _source("hermes_cli/cli_loops_mixin.py")
        assert 'prompt = decision.get("continuation_prompt")' in src
        assert "self._pending_input.put(prompt)" in src

    def test_the_item_prompt_becomes_the_next_turns_input(self):
        _config(self.home, multi=True)
        cli = _CLI(_manager_mock())

        cli._maybe_continue_goal_after_turn()

        assert cli._pending_input.items == [CONT_PROMPT]

    def test_no_continuation_queues_nothing(self):
        _config(self.home, multi=True)
        cli = _CLI(_manager_mock(should_continue=False))

        cli._maybe_continue_goal_after_turn()

        assert cli._pending_input.items == []

    def test_an_empty_prompt_queues_nothing(self):
        """A continue decision without a prompt must not send an empty user turn."""
        _config(self.home, multi=True)
        cli = _CLI(_manager_mock(prompt=""))

        cli._maybe_continue_goal_after_turn()

        assert cli._pending_input.items == []


# ── caller 2: the webapp (prompt.submit) ──────────────────────────────


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Admitted:
    def __enter__(self):
        return True

    def __exit__(self, *exc):
        return False


class TestWebapp(_HomeCase):
    def test_call_site_returns_the_prompt_as_the_followup(self):
        src = _source("tui_gateway/prompt_turn.py")
        assert 'cont_prompt := decision.get("continuation_prompt") or ""' in src
        assert "goal_followup = cont_prompt" in src
        assert '_dispatch_followup_turn(rid, sid, session, goal_followup, "goal continuation dispatch")' in src

    def _followup(self, mgr) -> object:
        """``_goal_followup_after_turn`` on a stub session; see test_goal_limits_wiring for the stubs."""
        from tui_gateway import prompt_turn

        session = {"session_key": SID, "agent": None}
        with (patch.object(prompt_turn, "_active_goal_manager", return_value=mgr),
              patch.object(prompt_turn, "_is_successful_goal_turn", return_value=True),
              patch.object(prompt_turn, "_plan_goal_compression_recovery", return_value=(None, None))):
            return prompt_turn._goal_followup_after_turn(SID, session, TURN_RESULT, "complete", ANSWER)

    def test_the_item_prompt_becomes_the_followup_turn(self):
        _config(self.home, multi=True)

        assert self._followup(_manager_mock()) == CONT_PROMPT

    def test_no_continuation_chains_nothing(self):
        _config(self.home, multi=True)

        assert not self._followup(_manager_mock(should_continue=False))

    def test_the_followup_is_submitted_as_a_user_prompt(self):
        """``_run_post_turn_followups`` hands the prompt to the submit path, not to a notice.

        The bodies in this module reference server.py globals bare (``method_ctx.bind_module``
        rebinds them at install time), so the few this path needs are supplied with
        ``create=True`` instead of starting a websocket server.
        """
        from tui_gateway import prompt_turn

        session = {"session_key": SID, "history_lock": _NullLock(), "running": False,
                   "transport": None}
        sent = []
        with (patch.object(prompt_turn, "_drain_queued_prompt", create=True, return_value=False),
              patch.object(prompt_turn, "_session_turn_admission", create=True,
                           new=lambda s: _Admitted()),
              patch.object(prompt_turn, "_emit", create=True, new=lambda *a, **k: None),
              patch.object(prompt_turn, "_hook_failure", create=True, new=lambda *a, **k: None),
              patch.object(prompt_turn, "_run_prompt_submit", create=True,
                           new=lambda rid, sid, sess, prompt: sent.append(prompt))):
            prompt_turn._run_post_turn_followups(None, SID, session, TURN_RESULT, CONT_PROMPT)

        assert sent == [CONT_PROMPT]


# ── caller 3: the gateway post-turn hook ──────────────────────────────


class _Adapter:
    def __init__(self):
        self._pending_messages = {}


class _Source:
    platform = None
    chat_id = "chat"
    message_id = None


class _Runner:
    """The real ``_post_turn_goal_continuation`` of ``GatewayGoalsMixin`` on a stub runner."""

    def __init__(self, mgr, adapter):
        self._mgr = mgr
        self._adapter = adapter
        self.enqueued = []

    async def _post_turn_manager(self, session_entry, label, module, load):
        return self._mgr

    def _inline_api_goal_owns_turn(self, source):
        return False

    def _turn_agent_for_source(self, source):
        return None

    async def _run_in_executor_with_context(self, func, *args):
        return func(*args)

    def _delivery_adapter_for(self, source):
        return self._adapter

    def _session_key_for_source(self, source):
        return SID

    def _enqueue_fifo(self, session_key, queued_event, adapter):
        self.enqueued.append((session_key, queued_event, adapter))

    def _synthetic_prompt_event(self, source, text, *, internal=False):
        from gateway.run_goals import GatewayGoalsMixin
        return GatewayGoalsMixin._synthetic_prompt_event(source, text, internal=internal)

    async def _defer_goal_status_notice_after_delivery(self, source, msg, *, run_generation=None):
        return None

    async def _post_turn_goal_continuation(self, **kw):
        # Resolved per call; see _CLI above.
        from gateway.run_goals import GatewayGoalsMixin
        return await GatewayGoalsMixin._post_turn_goal_continuation(self, **kw)


class TestGateway(_HomeCase):
    def test_call_site_enqueues_the_prompt_as_an_event(self):
        src = _source("gateway/run_goals.py")
        assert 'prompt = decision.get("continuation_prompt") or ""' in src
        assert "self._synthetic_prompt_event(source, prompt)" in src

    def _drive(self, mgr) -> _Runner:
        runner = _Runner(mgr, _Adapter())
        asyncio.run(runner._post_turn_goal_continuation(
            session_entry=MagicMock(session_id=SID), source=_Source(), final_response=ANSWER,
            agent_result=TURN_RESULT))
        return runner

    def test_the_item_prompt_becomes_the_next_turns_event_text(self):
        _config(self.home, multi=True)

        runner = self._drive(_manager_mock())

        assert len(runner.enqueued) == 1
        session_key, event, adapter = runner.enqueued[0]
        assert session_key == SID
        assert event.text == CONT_PROMPT

    def test_the_continuation_event_is_a_user_text_turn(self):
        """Not an internal event: the model must see it as the user's next message."""
        from gateway.platforms.event import MessageType

        _config(self.home, multi=True)

        _, event, _ = self._drive(_manager_mock()).enqueued[0]

        assert event.message_type == MessageType.TEXT
        assert event.internal is False

    def test_no_continuation_enqueues_nothing(self):
        _config(self.home, multi=True)

        assert self._drive(_manager_mock(should_continue=False)).enqueued == []

    def test_an_empty_prompt_enqueues_nothing(self):
        _config(self.home, multi=True)

        assert self._drive(_manager_mock(prompt="")).enqueued == []


# ── caller 4: the api_server inline loop ──────────────────────────────


class _InlineAdapter:
    def __init__(self, *results):
        self.calls = []
        self._results = [(r, {}) for r in results]

    async def _run_agent(self, **kw):
        self.calls.append(kw)
        return self._results.pop(0)

    async def _conversation_history_for_session(self, sid):
        return [{"role": "assistant", "content": ANSWER}]


class TestApiServerInline(_HomeCase):
    def test_call_site_reruns_the_turn_with_the_prompt_as_user_message(self):
        src = _source("gateway/platforms/api_server_goals.py")
        assert 'prompt = decision.get("continuation_prompt") or ""' in src
        assert "user_message=prompt" in src

    def _runner(self, home, adapter):
        _config(home, api_server="inline", multi=True)
        from gateway.platforms.api_server_goals import make_goal_run_agent

        run = make_goal_run_agent(adapter)
        assert run is not None
        return run

    def test_the_item_prompt_becomes_the_next_turns_user_message(self):
        # Two turns: the first is judged "continue", the second ends the loop.
        adapter = _InlineAdapter(TURN_RESULT, TURN_RESULT)
        run = self._runner(self.home, adapter)
        mgr = _manager_mock()
        mgr.evaluate_after_turn.side_effect = [
            {"should_continue": True, "continuation_prompt": CONT_PROMPT, "message": "",
             "status": "active"},
            {"should_continue": False, "continuation_prompt": None, "message": "",
             "status": "active"},
        ]
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert len(adapter.calls) == 2
        assert adapter.calls[0]["user_message"] == GOAL
        assert adapter.calls[1]["user_message"] == CONT_PROMPT

    def test_no_continuation_runs_one_turn(self):
        adapter = _InlineAdapter(TURN_RESULT)
        run = self._runner(self.home, adapter)
        mgr = _manager_mock(should_continue=False)
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert len(adapter.calls) == 1

    def test_an_empty_prompt_runs_one_turn(self):
        adapter = _InlineAdapter(TURN_RESULT)
        run = self._runner(self.home, adapter)
        mgr = _manager_mock(prompt="")
        with patch("hermes_cli.goals.GoalManager", return_value=mgr):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert len(adapter.calls) == 1


class TestEveryCaller(unittest.TestCase):
    def test_every_caller_sends_the_continuation_as_the_next_turn(self):
        """No goal loop caller may read the item prompt and then drop it."""
        sites = {
            "cli": ("hermes_cli/cli_loops_mixin.py", "self._pending_input.put(prompt)"),
            "webapp": ("tui_gateway/prompt_turn.py", "goal_followup = cont_prompt"),
            "gateway": ("gateway/run_goals.py", "self._synthetic_prompt_event(source, prompt)"),
            "api_server": ("gateway/platforms/api_server_goals.py", "user_message=prompt"),
        }
        missing = [name for name, (src, call) in sites.items() if call not in _source(src)]
        assert missing == []
