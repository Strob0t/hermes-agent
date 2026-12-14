# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Real GatewayRunner run: /goal pause and /goal clear keep real /queue items.

The goal manager, the /goal command handler, the busy /queue handler, the post-turn continuation
path and the pending-continuation cleanup are the real code. Stubbed: the chat adapter, the session
store, the agent (it answers at once) and the aux judge (it always says "continue").
"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

GOAL = "write the report"
QUEUE_TEXT = "QUEUE-ITEM-REAL: reply ok"
IDLE_TICKS = 3


def log(msg):
    print(f"{time.strftime('%H:%M:%S')}.{int(time.time() * 1000) % 1000:03d} {msg}", flush=True)


def _make_home(test):
    tmp = tempfile.TemporaryDirectory(dir="/tmp")
    test.addCleanup(tmp.cleanup)
    home = Path(tmp.name) / "hermes-home"
    home.mkdir()
    # owner_gate off: with it on, the goal waits for a "go" and the /queue message would pause it.
    (home / "config.yaml").write_text(
        "goals:\n  max_turns: 50\n  multi: true\n  owner_gate: false\n"
        "  limits: {idle_pause_after: 3, stall_pause_after: 3}\n", encoding="utf-8")
    env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
    env.start()
    test.addCleanup(env.stop)
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    token = set_hermes_home_override(str(home))  # health: allow HX016 -- test pins the home override directly to isolate state
    from hermes_cli.goals import manager as goals
    goals._DB_CACHE.clear()
    goals._get_session_db()

    def _restore():
        reset_hermes_home_override(token)
        goals._DB_CACHE.clear()

    test.addCleanup(_restore)
    return home


def _build(session_id):
    from gateway.platforms.base import BasePlatformAdapter, Platform, PlatformConfig
    from gateway.platforms.event import MessageEvent, MessageType
    from gateway.run import GatewayRunner
    from gateway.session import SessionSource

    class StubAdapter(BasePlatformAdapter):
        def __init__(self):
            super().__init__(PlatformConfig(enabled=True, token="test"), Platform.TELEGRAM)

        async def connect(self, *, is_reconnect=False):
            return True

        async def disconnect(self):
            self._mark_disconnected()

        async def send(self, chat_id, content, reply_to=None, metadata=None):
            return None

        async def get_chat_info(self, chat_id):
            return {"id": chat_id, "type": "dm"}

    class Entry:
        pass

    entry = Entry()
    entry.session_id = session_id

    class Store:
        def get_or_create_session(self, source, **_kw):
            return entry

    source = SessionSource(platform=Platform.TELEGRAM, chat_id="123", chat_type="dm", user_id="1")
    runner = GatewayRunner.__new__(GatewayRunner)
    runner._BUSY_QUEUE_MAX_PENDING = 5
    adapter = StubAdapter()
    runner._delivery_adapter_for = lambda src: adapter
    runner._session_key_for_source = lambda src: "telegram:dm:123"
    runner.session_store = Store()
    runner.config = {"goals": {"max_turns": 50}}
    return runner, adapter, source, entry, MessageEvent, MessageType


def _slash(MessageEvent, MessageType, source, text):
    return MessageEvent(text=text, message_type=MessageType.COMMAND, source=source, message_id=text)


def _counts(runner, adapter, key):
    events = []
    slot = adapter._pending_messages.get(key)
    if slot is not None:
        events.append(("slot", slot))
    state = runner._peek_session_state(key)
    for e in (state.conversation.queued_events if state else []):
        events.append(("overflow", e))
    cont = [(w, e) for w, e in events if runner._is_goal_continuation_event(e)]
    queue = [(w, e) for w, e in events if not runner._is_goal_continuation_event(e)]
    return cont, queue


def _log_counts(label, runner, adapter, key):
    cont, queue = _counts(runner, adapter, key)
    log(f"{label}: continuations={len(cont)} (slot={sum(w == 'slot' for w, _ in cont)},"
        f" overflow={sum(w == 'overflow' for w, _ in cont)}) queue_items={len(queue)}"
        f" (slot={sum(w == 'slot' for w, _ in queue)}, overflow={sum(w == 'overflow' for w, _ in queue)})")
    return len(cont), len(queue)


async def _run_turn(runner, adapter, source, entry, key, received):
    """Stub agent: take the next queued input, answer at once, run the real post-turn goal hook."""
    state = runner._peek_session_state(key)
    event = adapter._pending_messages.pop(key, None)
    if event is None and state and state.conversation.queued_events:
        event = state.conversation.queued_events.pop(0)
    elif event is not None and state and state.conversation.queued_events:
        adapter._pending_messages[key] = state.conversation.queued_events.pop(0)
    if event is None:
        return None
    received.append(event.text)
    log(f"agent turn input: {event.text[:60]!r}")
    await runner._post_turn_goal_continuation(
        session_entry=entry, source=source, final_response="partial work done")
    return event


async def _scenario(verb):
    from hermes_cli.goals import manager as goals
    sid = f"gw-run-{verb}-{int(time.time())}"
    runner, adapter, source, entry, MessageEvent, MessageType = _build(sid)
    key = "telegram:dm:123"
    received = []
    log(f"== run {verb}: session {sid}")

    out = await runner._handle_goal_command(_slash(MessageEvent, MessageType, source, f"/goal {GOAL}"))
    log(f"/goal set answer: {out!r}")
    log(f"goal state: status={goals.GoalManager(sid).state.status}")
    await _run_turn(runner, adapter, source, entry, key, received)  # kickoff turn, judge says continue
    cont_n, _ = _log_counts("after kickoff turn (continuation queued by the runner)", runner, adapter, key)
    assert cont_n >= 1

    answer = await runner._busy_queue_command(
        _slash(MessageEvent, MessageType, source, f"/queue {QUEUE_TEXT}"), key, source)
    log(f"/queue answer: {answer!r}")
    cont_before, queue_before = _log_counts(f"right before /goal {verb}", runner, adapter, key)
    assert cont_before >= 1 and queue_before == 1

    out = await runner._handle_goal_command(_slash(MessageEvent, MessageType, source, f"/goal {verb}"))
    log(f"/goal {verb} answer: {out!r}")
    log(f"goal state after: status={goals.GoalManager(sid).state.status}"
        f" has_goal={goals.GoalManager(sid).has_goal()}")
    cont_after, queue_after = _log_counts(f"right after /goal {verb}", runner, adapter, key)
    assert cont_after == 0 and queue_after == 1

    await _run_turn(runner, adapter, source, entry, key, received)
    queue_ran = any(QUEUE_TEXT in t for t in received)
    log(f"queue item ran: {queue_ran}")
    assert queue_ran

    for tick in range(1, IDLE_TICKS + 1):
        await _run_turn(runner, adapter, source, entry, key, received)
        await runner._post_turn_goal_continuation(
            session_entry=entry, source=source, final_response="idle")
        c, _q = _log_counts(f"idle tick {tick}", runner, adapter, key)
        assert c == 0
    assert sum("[Continuing toward your standing goal]" in t for t in received) == 0
    log(f"RESULT {verb}: cont_before={cont_before} queue_before={queue_before}"
        f" cont_after={cont_after} queue_ran={'yes' if queue_ran else 'no'}")


class GoalVerbQueueTests(unittest.TestCase):
    def setUp(self):
        self.home = _make_home(self)

    def _check_goal_verb_keeps_real_queue_item(self, verb):
        from hermes_cli.goals import manager as goals
        with patch("hermes_cli.goals.manager.judge_goal",
                   return_value=("continue", "needs more steps", False, None, False)):
            asyncio.run(_scenario(verb))
        goals._DB_CACHE.clear()

    def test_goal_verb_keeps_real_queue_item_0(self):
        self._check_goal_verb_keeps_real_queue_item("pause")

    def test_goal_verb_keeps_real_queue_item_1(self):
        self._check_goal_verb_keeps_real_queue_item("clear")
