"""The post-turn hooks (/goal judge, /loop completion) of a messaging turn run after its answer is sent.

The goal verifier can take minutes (``hermes_cli/goal_verifier.py``); awaited inside the handler it
held the finished answer back until the verdict. The handler now returns at once. A tracked task,
started in the turn's own context (profile scope, captured execution result), waits for the adapter's
post-delivery callback and then runs the hooks. The callback waits for the task behind a shield: the
adapter keeps the session guard while the hooks run, so a user message sent meanwhile queues as the
next turn and the continuation queues behind it, as before. The callback slot is bounded
(``_POST_DELIVERY_CALLBACK_TIMEOUT_SECONDS``); a longer verifier outlives it and finds the session idle,
see ``queue_goal_continuation``.

A local (desktop) turn is an authority admission: the drain takes the slot off the local adapter
(``session_ingress._take_post_delivery``) and fires it once the answer is published and sent
(``fire_post_delivery``). Its continuation is an authority admission (``admit_route_wake``), queued
behind any input committed meanwhile. Webhook routes and adapters that cannot push keep the inline
hooks: a webhook finalizer waits for the continuation admission the turn's settlement must see.

A session without a stored goal or loop also runs them inline: no judge can hold its answer back, and
the late path only kept the drain busy after the settlement, so queued notices were joined into 1 turn.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
from typing import Any

from gateway.config import Platform
from gateway.platforms.base_post_delivery import turn_run_generation

logger = logging.getLogger("gateway.run")

# True inside the hook task: the answer is out, so a status notice is sent directly, never deferred
# into a post-delivery slot nobody fires any more.
after_delivery: contextvars.ContextVar[bool] = contextvars.ContextVar("post_turn_after_delivery", default=False)

# Upper bound for the wait on the delivery signal: a turn whose adapter never fires its callback
# (a lost slot) still runs its hooks.
DELIVERY_WAIT_SECONDS = 120.0


def _deferring_adapter(runner: Any, source: Any, session_key: str) -> Any:
    if getattr(source, "platform", None) == Platform.WEBHOOK:
        return None
    from gateway.wake import adapter_supports_push
    adapter = runner._delivery_adapter_for(source)
    if adapter is None or not adapter_supports_push(adapter):
        return None
    from gateway.session_ingress import executing_admission
    if executing_admission.get():
        if getattr(adapter, "gateway_runner", None) is None:
            # Without a runner the admission's sender never learns the turn's generation
            # (``session_ingress.dispatch_shared_busy``), so it cannot fire the slot: no delivery signal.
            return None
    else:
        active = getattr(adapter, "_active_sessions", None)
        if not active or session_key not in active:
            # Outside an authority admission only an active adapter delivery task holds the session
            # guard and fires the post-delivery slot; without one, deferring waits DELIVERY_WAIT_SECONDS.
            return None
    return adapter if callable(getattr(adapter, "register_post_delivery_callback", None)) else None


def _stores_no_goal_or_loop(session_id: str) -> bool:
    """Read raw: the managers' loaders answer an unreadable store with "no goal"."""
    from hermes_cli.goals.manager import _get_session_db
    from persistence.core.identity import SessionId
    db = _get_session_db()
    row = db.sessions.get(SessionId(session_id)) if db is not None else None
    if db is None or row is None or row.ended_at is not None:
        return False  # an ended row: the hooks resolve its continuation, which may hold the goal
    return not any(db.state_meta.get(f"{kind}:{session_id}") for kind in ("goal", "loop"))


async def _nothing_to_judge(runner: Any, session_key: str | None, event: Any) -> bool:
    """True only on proof that the hooks of this turn cannot start a judge. Any stored goal or loop
    counts, also a paused or finished one: a ``/goal resume`` may revive it while the hooks run. A goal
    set after this check is younger than the turn, and ``_post_turn_goal_continuation`` skips it."""
    if getattr(event, "_setup_ended", False) is True:
        return False  # the hooks then work on the session the setup ended, not on the routed one
    try:
        entry = runner.session_store.lookup_by_session_key(session_key)
        return entry is not None and await runner._run_in_executor_with_context(
            _stores_no_goal_or_loop, entry.session_id)
    except Exception:  # health: allow BLE001 -- no proof: the late path is always correct; traceback logged
        logger.debug("post-turn hooks: goal check failed, running them after delivery", exc_info=True)
        return False


async def run_post_turn_hooks(runner: Any, *, goal_turn_sid: str, turn_result: Any, **hook_kwargs: Any) -> bool:
    """Run or schedule the turn's post-turn hooks. True when the hook task took over the
    goal-turn marker (``note_goal_turn_end``); False when the hooks already ran inline."""
    source, event = hook_kwargs.get("source"), hook_kwargs.get("event")
    adapter = session_key = generation = None
    try:
        generation = turn_run_generation(event)
        session_key = runner._session_key_for_source(source) if source is not None else None
        adapter = _deferring_adapter(runner, source, session_key) if generation is not None and session_key else None
    except Exception:
        logger.debug("post-turn hooks: no deferring adapter, running them inline", exc_info=True)
    if adapter is None or await _nothing_to_judge(runner, session_key, event):
        try:
            await runner._run_post_turn_hooks(**hook_kwargs)
        except Exception:
            logger.debug("post-turn hook failed", exc_info=True)
        return False
    delivered = asyncio.Event()
    task = runner._retain_background_task(asyncio.create_task(
        _hooks_after_delivery(runner, delivered, goal_turn_sid, turn_result, hook_kwargs)))
    tasks = runner.__dict__.setdefault("_post_turn_tasks", {})
    tasks[session_key] = task
    task.add_done_callback(lambda done: tasks.pop(session_key, None) if tasks.get(session_key) is done else None)

    async def _on_delivered() -> None:
        delivered.set()
        await _wait_hook_task(task)

    try:
        adapter.register_post_delivery_callback(session_key, _on_delivered, generation=generation)
    except Exception:
        logger.debug("post-turn hooks: post-delivery registration failed, running now", exc_info=True)
        delivered.set()
    return True


async def _hooks_after_delivery(
    runner: Any, delivered: asyncio.Event, goal_turn_sid: str, turn_result: Any, hook_kwargs: dict,
) -> None:
    from hermes_cli.goal_restart import note_goal_turn_end
    try:
        await asyncio.wait_for(delivered.wait(), DELIVERY_WAIT_SECONDS)
    except TimeoutError:
        logger.warning("post-turn hooks: no delivery signal within %.0fs; running them now", DELIVERY_WAIT_SECONDS)
    after_delivery.set(True)
    try:
        await runner._run_post_turn_hooks(**hook_kwargs)
    except Exception:
        logger.exception("post-turn hooks failed after delivery")
    # Not on cancellation (shutdown): the kept marker lets the next start resume the goal.
    await asyncio.to_thread(note_goal_turn_end, goal_turn_sid, turn_result)


async def _wait_hook_task(task: asyncio.Task) -> None:
    """Wait for the hook task. Its cancellation (shutdown) ends the wait; only a cancellation of the
    waiter itself propagates."""
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise


async def await_previous_post_turn(runner: Any, session_key: str) -> None:
    """A new turn of *session_key* starts only once the previous turn's hooks ended, so two goal
    judges never run at once and a continuation queues behind the message that arrived meanwhile.
    The hooks resolve the session themselves, so the wait has the setup deadline (``HERMES_AGENT_TIMEOUT``,
    ``<= 0`` = unbounded): a wedged hook task cannot hold every later turn of the session."""
    task = getattr(runner, "_post_turn_tasks", {}).get(session_key)
    if task is not None and not task.done():
        from gateway.run import _float_env
        delay = _float_env("HERMES_AGENT_TIMEOUT", 1800)
        logger.info("Turn for %s waits for the previous turn's post-turn hooks", session_key)
        try:
            await asyncio.wait_for(_wait_hook_task(task), delay if delay > 0 else None)
        except TimeoutError:
            logger.warning("Post-turn hooks of %s still run after %.0fs; the turn starts without them",
                           session_key, delay)
        except Exception:  # health: allow BLE001 -- a failed hook task never blocks the next turn
            logger.debug("post-turn hooks: previous hook task failed", exc_info=True)


def continuation_superseded(runner: Any, session_key: str, run_generation: int | None) -> bool:
    """After delivery a /stop or /new may have moved the session on: a newer turn then judges the
    goal itself, so this verdict's continuation is dropped."""
    if after_delivery.get() and run_generation is not None and not runner._is_session_run_current(
            session_key, run_generation):
        logger.info("goal continuation: a newer turn of %s owns the goal; dropping this one", session_key)
        return True
    return False


def queue_goal_continuation(
    runner: Any, adapter: Any, session_key: str, event: Any, run_generation: int | None = None,
) -> None:
    """Queue a goal continuation on the adapter FIFO. After delivery the turn's adapter task may have
    released the session already (a verifier longer than the callback bound): a newer turn then
    judges the goal itself, so this verdict's continuation is dropped; an idle session starts it as
    its next turn, since nothing would drain the FIFO."""
    if continuation_superseded(runner, session_key, run_generation):
        return
    idle = (after_delivery.get() and session_key not in getattr(adapter, "_active_sessions", {session_key: None})
            and not runner._is_session_running(session_key))
    if idle and callable(getattr(adapter, "_start_session_processing", None)):
        event._gateway_accepted = True
        event._mute_exempt = True
        adapter._start_session_processing(event, session_key)
        return
    runner._enqueue_fifo(session_key, event, adapter)
