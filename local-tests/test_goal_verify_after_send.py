"""The turn answer is delivered before the goal verifier runs (owner decision 2A).

A real ``BasePlatformAdapter`` task delivers the turn; its handler ends the turn the way
``GatewayInboundMixin._handle_message`` does (``run_post_turn_hooks``). The runner is a bare
``GatewayRunner`` whose ``_run_post_turn_hooks`` is a slow verifier that uses the real notice
deferral and the real continuation queue.
"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

import gateway.platforms.base as base_mod
from gateway.config import Platform, PlatformConfig
from gateway.platforms.base import BasePlatformAdapter
from gateway.platforms.event import MessageEvent, MessageType
from gateway.run import GatewayRunner
from gateway.run_post_turn import await_previous_post_turn, queue_goal_continuation, run_post_turn_hooks
from gateway.session import SessionSource, build_session_key
from gateway.session_ingress import executing_admission
from hermes_cli import goal_restart

CONTINUATION = "[Continuing toward your standing goal]\nGoal: ship it"
NOTICE = "goal: not done yet, continuing"


class _Adapter(BasePlatformAdapter):
    def __init__(self) -> None:
        super().__init__(PlatformConfig(enabled=True, token="x"), Platform.SLACK)
        self.sent: list[str] = []

    async def start(self):  # pragma: no cover - unused
        pass

    async def stop(self):  # pragma: no cover - unused
        pass

    async def connect(self, *, is_reconnect: bool = False) -> bool:  # pragma: no cover - unused
        return True

    async def disconnect(self):  # pragma: no cover - unused
        pass

    async def get_chat_info(self, chat_id):  # pragma: no cover - unused
        return {}

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        self.sent.append(content)
        return SimpleNamespace(success=True, message_id=f"m{len(self.sent)}")


class _StampedEvent(MessageEvent):
    """An event with the run generation that ``run_turn_prepare`` sets at runtime."""
    _hermes_run_generation: int | None = None


class _Harness:
    def __init__(self, *, fail: bool = False, continue_once: bool = True) -> None:
        self.adapter = _Adapter()
        self.source = SessionSource(platform=Platform.SLACK, chat_id="C1", chat_type="channel",
                                    user_id="U1", thread_id="T1")
        self.key = build_session_key(self.source)
        runner = GatewayRunner.__new__(GatewayRunner)
        runner.adapters = {Platform.SLACK: self.adapter}
        runner.config = SimpleNamespace(  # ty: ignore[invalid-assignment]
            group_sessions_per_user=True, thread_sessions_per_user=False)
        runner._session_key_for_source = lambda source: self.key
        self.runner = runner
        self.handled: list[str] = []
        self.release = asyncio.Event()
        self.verdicts = 0
        self.fail, self.continue_once = fail, continue_once
        self.hook_kwargs: list[dict] = []
        runner._run_post_turn_hooks = self._slow_verifier
        self.adapter.set_message_handler(self._handle)

    async def _slow_verifier(self, **kwargs):
        self.hook_kwargs.append(kwargs)
        await self.release.wait()
        self.verdicts += 1
        if self.fail:
            raise RuntimeError("verifier crashed")
        generation = kwargs["event"]._hermes_run_generation
        await self.runner._defer_goal_status_notice_after_delivery(
            self.source, NOTICE, run_generation=generation)
        if self.continue_once and self.verdicts == 1:
            queue_goal_continuation(
                self.runner, self.adapter, self.key,
                self.runner._synthetic_prompt_event(self.source, CONTINUATION), generation)

    async def _handle(self, event):
        self.handled.append(event.text)
        await await_previous_post_turn(self.runner, self.key)
        generation = self.runner._begin_session_run_generation(self.key)
        event._hermes_run_generation = generation
        self.runner._bind_adapter_run_generation(self.adapter, self.key, generation)
        await run_post_turn_hooks(
            self.runner, goal_turn_sid="", turn_result=None, agent_result={"final_response": "x"},
            source=self.source, is_internal=False, event=event, turn_agent=None)
        return f"answer-{len(self.handled)}"

    async def start(self, text: str = "do it") -> asyncio.Task:
        """Deliver one inbound message through the adapter's real entry point; return its session task."""
        event = MessageEvent(text=text, message_type=MessageType.TEXT, source=self.source)
        await self.adapter.handle_message(event)
        return self.adapter._session_tasks[self.key]


async def _until(predicate, steps: int = 200) -> None:
    for _ in range(steps):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


@pytest.mark.asyncio
async def test_answer_is_delivered_before_a_slow_verifier_ends():
    h = _Harness()
    task = await h.start()
    await _until(lambda: h.hook_kwargs)
    assert h.adapter.sent == ["answer-1"]
    assert h.verdicts == 0, "the verifier is still running after the send"
    assert not task.done(), "the adapter task holds the session while the hooks run"
    h.release.set()
    await _until(lambda: len(h.adapter.sent) >= 3)
    assert h.adapter.sent[:3] == ["answer-1", NOTICE, "answer-2"]


@pytest.mark.asyncio
async def test_exactly_one_continuation_after_delivery_and_notice_after_answer():
    h = _Harness()
    h.release.set()
    await (await h.start())
    await _until(lambda: h.verdicts == 2 and len(h.adapter.sent) == 4)
    for _ in range(20):
        await asyncio.sleep(0.01)
    assert h.handled == ["do it", CONTINUATION], "exactly 1 continuation turn"
    assert h.adapter.sent == ["answer-1", NOTICE, "answer-2", NOTICE], "each notice follows its answer"


@pytest.mark.asyncio
async def test_hook_exception_does_not_change_the_answer(caplog):
    h = _Harness(fail=True)
    h.release.set()
    with caplog.at_level(logging.ERROR, logger="gateway.run"):
        await (await h.start())
        await _until(lambda: h.verdicts == 1)
        await asyncio.sleep(0.05)
    assert h.adapter.sent == ["answer-1"]
    assert h.handled == ["do it"]
    assert any("post-turn hooks failed after delivery" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_hooks_get_the_same_arguments():
    h = _Harness(continue_once=False)
    h.release.set()
    await (await h.start())
    await _until(lambda: h.verdicts == 1)
    kwargs = h.hook_kwargs[0]
    assert set(kwargs) == {"agent_result", "source", "is_internal", "event", "turn_agent"}
    assert kwargs["agent_result"] == {"final_response": "x"} and kwargs["source"] is h.source


@pytest.mark.asyncio
async def test_user_message_during_verifier_runs_before_the_continuation():
    h = _Harness()
    task = await h.start()
    await _until(lambda: h.hook_kwargs)
    user = MessageEvent(text="new question", message_type=MessageType.TEXT, source=h.source)
    await h.adapter.handle_message(user)
    assert h.adapter._pending_messages.get(h.key) is user, "queued behind the running hooks"
    h.release.set()
    await task
    await _until(lambda: len(h.handled) == 2 and h.verdicts == 2)
    assert h.handled == ["do it", "new question"], "the user message is the next turn"
    # The runner's own turn promotes this overflow head after the user turn (run_turn ``_promote_queued_event``).
    queued = h.runner._session_state(h.key).conversation.queued_events
    assert [e.text for e in queued] == [CONTINUATION], "the continuation waits behind it, not lost"


@pytest.mark.asyncio
async def test_verifier_longer_than_the_callback_bound(monkeypatch):
    monkeypatch.setattr(base_mod, "_POST_DELIVERY_CALLBACK_TIMEOUT_SECONDS", 0.05)
    h = _Harness()
    await (await h.start())
    assert h.adapter.sent == ["answer-1"] and h.verdicts == 0
    assert h.key not in h.adapter._active_sessions, "the adapter released the session"
    h.release.set()
    await _until(lambda: h.verdicts == 2 and len(h.adapter.sent) == 4)
    assert h.handled == ["do it", CONTINUATION]
    assert h.adapter.sent == ["answer-1", NOTICE, "answer-2", NOTICE]


@pytest.mark.asyncio
async def test_next_turn_waits_for_the_previous_hooks(monkeypatch):
    monkeypatch.setattr(base_mod, "_POST_DELIVERY_CALLBACK_TIMEOUT_SECONDS", 0.05)
    h = _Harness(continue_once=False)
    await (await h.start())
    second = await h.start("next")
    await asyncio.sleep(0.1)
    assert h.adapter.sent == ["answer-1"], "the second turn did not run beside the open verifier"
    h.release.set()
    await second
    await _until(lambda: h.verdicts == 2)
    assert h.adapter.sent == ["answer-1", NOTICE, "answer-2", NOTICE]


@pytest.mark.asyncio
async def test_stale_continuation_is_dropped_when_a_newer_turn_started(monkeypatch):
    monkeypatch.setattr(base_mod, "_POST_DELIVERY_CALLBACK_TIMEOUT_SECONDS", 0.05)
    h = _Harness()
    await (await h.start())
    h.runner._begin_session_run_generation(h.key)  # /new or /stop moved the session on
    h.release.set()
    await _until(lambda: h.verdicts == 1)
    await asyncio.sleep(0.05)
    assert h.handled == ["do it"]
    assert h.key not in h.adapter._pending_messages


@pytest.mark.asyncio
async def test_cancelled_hook_task_keeps_the_goal_marker(monkeypatch):
    ended: list = []
    monkeypatch.setattr(goal_restart, "note_goal_turn_end", lambda sid, result=None: ended.append(sid))
    monkeypatch.setattr(base_mod, "_POST_DELIVERY_CALLBACK_TIMEOUT_SECONDS", 0.05)
    h = _Harness()
    await (await h.start())
    pending = [t for t in h.runner._background_tasks if not t.done()]
    assert len(pending) == 1, "the hook task is tracked for shutdown"
    pending[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending[0]
    assert ended == [], "a cancelled verifier keeps the marker for resume_on_start"
    assert h.handled == ["do it"]


@pytest.mark.asyncio
async def test_finished_hooks_clear_the_goal_marker(monkeypatch):
    ended: list = []
    monkeypatch.setattr(goal_restart, "note_goal_turn_end", lambda sid, result=None: ended.append(sid))
    h = _Harness(continue_once=False)
    h.release.set()
    await (await h.start())
    await _until(lambda: ended == [""])


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [False, True])
async def test_admitted_turn_defers_only_when_its_adapter_can_signal_the_delivery(bound):
    """The authority hands a turn's run generation only to an adapter that has its runner. Without it a
    busy follow-up never fires its slot, and the next turn waited for the signal up to 120 seconds."""
    h = _Harness(continue_once=False)
    h.release.set()
    if bound:
        h.adapter.gateway_runner = h.runner
    event = _StampedEvent(text="do it", message_type=MessageType.TEXT, source=h.source)
    event._hermes_run_generation = h.runner._begin_session_run_generation(h.key)
    token = executing_admission.set(True)
    try:
        deferred = await run_post_turn_hooks(
            h.runner, goal_turn_sid="", turn_result=None, agent_result={"final_response": "x"},
            source=h.source, is_internal=False, event=event, turn_agent=None)
    finally:
        executing_admission.reset(token)
    assert deferred is bound
    if bound:
        assert h.verdicts == 0, "the hooks wait for the delivery"
        await h.adapter._post_delivery_callbacks.pop(h.key)[1]()
    await asyncio.wait_for(await_previous_post_turn(h.runner, h.key), 1)
    assert h.verdicts == 1


@pytest.mark.asyncio
async def test_direct_turn_without_active_adapter_session_runs_hooks_inline():
    """Outside an authority admission only an active adapter task fires the post-delivery slot."""
    h = _Harness(continue_once=False)
    h.release.set()
    event = _StampedEvent(text="do it", message_type=MessageType.TEXT, source=h.source)
    event._hermes_run_generation = h.runner._begin_session_run_generation(h.key)
    deferred = await run_post_turn_hooks(
        h.runner, goal_turn_sid="", turn_result=None, agent_result={"final_response": "x"},
        source=h.source, is_internal=False, event=event, turn_agent=None)
    assert deferred is False
    assert h.verdicts == 1
    assert "_post_turn_tasks" not in vars(h.runner)
    await asyncio.wait_for(await_previous_post_turn(h.runner, h.key), 1)


@pytest.mark.asyncio
async def test_cancelled_hook_task_does_not_cancel_the_waiting_turn():
    h = _Harness(continue_once=False)
    await (await h.start())
    hook_task = vars(h.runner)["_post_turn_tasks"][h.key]
    waiter = asyncio.create_task(await_previous_post_turn(h.runner, h.key))
    await asyncio.sleep(0.01)
    hook_task.cancel()
    await waiter
    assert not waiter.cancelled(), "a shutdown of the hooks does not cancel the next turn"
