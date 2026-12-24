"""A desktop (LOCAL) turn's answer is published before the goal verifier runs (owner decision 2026-12-18 A).

The real session authority drains a local conversation's FIFO. The turn handler ends the way
``GatewayInboundMixin._handle_message`` does (``run_post_turn_hooks``); the runner's
``_run_post_turn_hooks`` is a slow verifier that uses the real notice path and the real local
continuation admission (``_admit_local_goal_continuation``).
"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
import pytest_asyncio

import gateway.platforms.base as base_mod
from gateway.config import Platform
from gateway.platforms.event import MessageEvent, MessageType
from gateway.run import GatewayRunner
from gateway.run_post_turn import await_previous_post_turn, run_post_turn_hooks
from gateway.session import SessionSource
from gateway.session_contract import Submission
from hermes_cli.goals import GoalManager, GoalState
from hermes_cli.loops import LoopState
from persistence_assembly import close_stores_under

CONTINUATION = "[Continuing toward your standing goal]\nGoal: ship it"
NOTICE = "goal: not done yet, continuing"


async def _local(tmp_path, monkeypatch):
    from gateway.config import GatewayConfig
    from gateway.session_authority import SessionAuthority, initialize_session_authority
    from gateway.session_contract import SessionActor
    from gateway.session_local import create_local_session
    from persistence_assembly import open_persistence, profile_scope

    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    monkeypatch.setattr(SessionAuthority, '_schedule', lambda self, ref: None)
    runner = GatewayRunner(GatewayConfig(sessions_dir=tmp_path / 'sessions'))
    persistence = open_persistence(profile_scope(home=tmp_path))
    monkeypatch.setattr(GatewayRunner, 'persistence', persistence)
    authority = await initialize_session_authority(runner, profile_id='default', instance_id='lc7',
                                                   persistence=persistence)
    actor = SessionActor('test-owner', 'default', frozenset({'session:create', 'session:submit', 'session:read'}),
                         'fixture')
    ref = create_local_session(authority, actor, dict(request_id='lc7', source='cli', model='fixture', toolsets=[]))
    return runner, authority, ref, actor


class _Harness:
    def __init__(self, runner, authority, ref, actor, *, fail=False, continue_once=True):
        self.runner, self.authority, self.ref, self.actor = runner, authority, ref, actor
        self.live = authority.sessions[ref.session_id]
        self.key = self.live.route
        self.frames: list[dict] = []
        self.live.event_stream.observers.add(self.frames.append)
        self.handled: list[str] = []
        self.release = asyncio.Event()
        self.verdicts = 0
        self.fail, self.continue_once = fail, continue_once
        self.requests = 0
        runner._handle_message = self._handle
        runner._run_post_turn_hooks = self._slow_verifier

    async def _slow_verifier(self, **kwargs):
        await self.release.wait()
        self.verdicts += 1
        if self.fail:
            raise RuntimeError("verifier crashed")
        generation = kwargs["event"]._hermes_run_generation
        await self.runner._defer_goal_status_notice_after_delivery(
            kwargs["source"], NOTICE, run_generation=generation)
        if self.continue_once and self.verdicts == 1:
            await self.runner._admit_local_goal_continuation(kwargs["source"], CONTINUATION, generation)

    async def _handle(self, event):
        self.handled.append(event.text)
        await await_previous_post_turn(self.runner, self.key)
        generation = self.runner._begin_session_run_generation(self.key)
        event._hermes_run_generation = generation
        await run_post_turn_hooks(
            self.runner, goal_turn_sid="", turn_result=None, agent_result={"final_response": "x"},
            source=event.source, is_internal=event.internal, event=event, turn_agent=None)
        return f"answer-{len(self.handled)}"

    async def submit(self, text):
        self.requests += 1
        await self.authority.submit(self.actor, Submission(f"r{self.requests}", self.ref, {"text": text}, "queue"))

    def drain(self) -> asyncio.Task:
        return asyncio.create_task(self.authority._drain(self.ref))

    def order(self) -> list[str | None]:
        """The answers and goal notices in the order the viewers saw them."""
        seen: list[str | None] = []
        for frame in self.frames:
            params = frame.get("params") or {}
            payload = params.get("payload") or {}
            kind = params.get("type")
            if kind == "message.complete" or (kind == "status.update" and payload.get("kind") == "goal"):
                seen.append(payload.get("text"))
        return seen

    def continuations(self) -> int:
        rows = self.authority.persistence.admissions.list(session_id=self.ref.session_id, pending_only=False)
        return sum("goal-continuation" in str(row.request_id) for row in rows)


_STORED = {
    "goal": lambda: GoalState(goal="ship it").to_json(),
    "loop": lambda: LoopState(prompt="look again").to_json(),
}


@pytest_asyncio.fixture
async def local(tmp_path, monkeypatch):
    runner, authority, ref, actor = await _local(tmp_path, monkeypatch)
    authority.sessions[ref.session_id].subscribers["desktop"] = actor

    def harness(*, stored: str | None = "goal", **kw):
        if stored:  # the slow verifier stands for a session that has something to judge
            authority.persistence.state_meta.set(f"{stored}:{ref.session_id}", _STORED[stored]())
        return _Harness(runner, authority, ref, actor, **kw)
    yield harness
    close_stores_under(authority.persistence.scope.profile_dir)


async def _until(predicate, steps: int = 500) -> None:
    for _ in range(steps):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


@pytest.mark.asyncio
async def test_local_answer_is_published_before_a_slow_verifier_ends(local):
    h = local()
    await h.submit("do it")
    drain = h.drain()
    await _until(lambda: h.order())
    assert h.order() == ["answer-1"]
    assert h.verdicts == 0, "the verifier is still running after the answer went out"
    h.release.set()
    await asyncio.wait_for(drain, 10)
    assert h.order() == ["answer-1", NOTICE, "answer-2", NOTICE], "each notice follows its answer"


@pytest.mark.asyncio
async def test_local_exactly_one_continuation_turn(local):
    h = local()
    h.release.set()
    await h.submit("do it")
    await asyncio.wait_for(h.drain(), 10)
    assert h.handled == ["do it", CONTINUATION]
    assert h.continuations() == 1
    assert h.verdicts == 2


@pytest.mark.asyncio
async def test_local_user_message_during_verifier_runs_before_the_continuation(local):
    h = local()
    await h.submit("do it")
    drain = h.drain()
    await _until(lambda: h.order())
    await h.submit("new question")
    h.release.set()
    await asyncio.wait_for(drain, 10)
    assert h.handled == ["do it", "new question", CONTINUATION], "the user message is the next turn"
    assert h.continuations() == 1


@pytest.mark.asyncio
async def test_local_stale_continuation_is_dropped(local):
    h = local()
    await h.submit("do it")
    drain = h.drain()
    await _until(lambda: h.order())
    h.runner._begin_session_run_generation(h.key)  # /new or /stop moved the session on
    h.release.set()
    await asyncio.wait_for(drain, 10)
    assert h.handled == ["do it"]
    assert h.continuations() == 0
    assert h.order() == ["answer-1", NOTICE]


@pytest.mark.asyncio
async def test_local_hook_error_keeps_the_answer(local, caplog):
    h = local(fail=True)
    h.release.set()
    await h.submit("do it")
    with caplog.at_level(logging.ERROR, logger="gateway.run"):
        await asyncio.wait_for(h.drain(), 10)
    assert h.order() == ["answer-1"]
    assert h.handled == ["do it"]
    rows = h.authority.persistence.admissions.list(session_id=h.ref.session_id, pending_only=False)
    assert [row.outcome for row in rows] == ["completed"]
    assert any("post-turn hooks failed after delivery" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_local_next_turn_waits_for_the_previous_hooks(local, monkeypatch):
    monkeypatch.setattr(base_mod, "_POST_DELIVERY_CALLBACK_TIMEOUT_SECONDS", 0.05)
    h = local(continue_once=False)
    await h.submit("do it")
    drain = h.drain()
    await _until(lambda: h.handled == ["do it"])
    await h.submit("next")  # after the first turn started: 2 waiting messages are 1 turn upstream
    await _until(lambda: h.handled == ["do it", "next"])
    await asyncio.sleep(0.1)
    assert h.order() == ["answer-1"], "the second turn did not run beside the open verifier"
    h.release.set()
    await asyncio.wait_for(drain, 10)
    assert h.order() == ["answer-1", NOTICE, "answer-2", NOTICE]


def _record_hooks(h) -> list[tuple[list, bool]]:
    """Replace the verifier: per run, the answers the viewers had by then and whether a hook task was open."""
    runs: list[tuple[list, bool]] = []

    async def hooks(**kwargs):
        runs.append((h.order(), bool(vars(h.runner).get("_post_turn_tasks"))))
    h.runner._run_post_turn_hooks = hooks
    return runs


@pytest.mark.asyncio
async def test_local_turn_without_goal_or_loop_leaves_no_hook_task(local):
    h = local(stored=None)
    runs = _record_hooks(h)
    await h.submit("do it")
    await asyncio.wait_for(h.drain(), 10)
    assert runs == [([], False)], "nothing can delay the answer: the hooks end with the turn"
    assert h.order() == ["answer-1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", ["goal", "loop"])
async def test_local_turn_with_a_goal_or_a_loop_keeps_the_late_hooks(local, stored):
    h = local(stored=stored)
    runs = _record_hooks(h)
    await h.submit("do it")
    await asyncio.wait_for(h.drain(), 10)
    assert runs == [(["answer-1"], True)], "the answer is out before the judge runs"


@pytest.mark.asyncio
@pytest.mark.parametrize("doubt", ["ended row", "unreadable store"])
async def test_local_turn_keeps_the_late_hooks_when_the_store_gives_no_proof(local, monkeypatch, doubt):
    h = local(stored=None)
    runs = _record_hooks(h)
    if doubt == "ended row":  # compressed or replaced: the hooks may resolve another session
        end = h.runner._handle_message

        async def ended(event):
            h.authority.persistence.sessions.end(h.ref.session_id, "compression")
            return await end(event)
        h.runner._handle_message = ended
    else:
        monkeypatch.setattr("hermes_cli.goals.manager._get_session_db", lambda: None)
    await h.submit("do it")
    await asyncio.wait_for(h.drain(), 10)
    assert runs == [(["answer-1"], True)]


@pytest.mark.asyncio
async def test_goal_set_after_the_check_does_not_hold_the_answer(local, monkeypatch):
    """The answer waits for the inline hooks: a goal set a moment later must not start a judge there."""
    judged: list[str] = []
    monkeypatch.setattr(GoalManager, "evaluate_after_turn", lambda self, *a, **k: judged.append("judge") or {})
    h = local(stored=None)
    real = GatewayRunner._run_post_turn_hooks

    async def hooks(**kwargs):
        await asyncio.to_thread(lambda: GoalManager(session_id=h.ref.session_id).set("ship it"))
        await real(h.runner, **kwargs)
    h.runner._run_post_turn_hooks = hooks
    await h.submit("do it")
    await asyncio.wait_for(h.drain(), 10)
    assert h.order() == ["answer-1"]
    assert h.authority.persistence.state_meta.get(f"goal:{h.ref.session_id}"), "the goal is stored"
    assert judged == [], "its client submits the kickoff"


@pytest.mark.asyncio
async def test_webhook_hooks_stay_inline():
    ran: list[str] = []
    runner = GatewayRunner.__new__(GatewayRunner)
    runner._session_key_for_source = lambda source: "agent:main:webhook:dm:w1"

    async def hooks(**kwargs):
        ran.append("hooks")
    runner._run_post_turn_hooks = hooks
    source = SessionSource(platform=Platform.WEBHOOK, chat_id="w1", chat_type="dm", user_id="u")
    event = MessageEvent(text="hook", message_type=MessageType.TEXT, source=source)
    event._hermes_run_generation = 1  # ty: ignore[missing-attribute] -- stamped at runtime like run_turn_prepare.py
    handed = await run_post_turn_hooks(
        runner, goal_turn_sid="", turn_result=None, agent_result=SimpleNamespace(), source=source,
        is_internal=True, event=event, turn_agent=None)
    assert handed is False, "the webhook turn keeps its goal marker and runs the hooks itself"
    assert ran == ["hooks"], "the hooks ran before the turn returned"
    assert "_post_turn_tasks" not in vars(runner)
