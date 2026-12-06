"""Opt-in /goal support for the OpenAI-compatible API server (``goals.api_server: inline``).

The API server runs one agent turn per HTTP request and never reached the goal loop, so a
``/goal <text>`` sent from Open WebUI went to the model as plain text. With the option on, the
chat-completions route runs the goal loop inside the same request: a ``/goal`` command is
dispatched through the shared handler, the kickoff turn runs, and the judge decides after each
turn whether a continuation turn runs. The turn budget of the goal bounds the request.
Off (the default), nothing here runs and the route is unchanged.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

GOAL_COMMAND_PREFIX = "/goal"


def api_server_goal_mode() -> str:
    """``goals.api_server`` from config: ``inline`` or ``off`` (default, also for garbage)."""
    try:
        from hermes_cli.config import load_config

        value = str((load_config().get("goals") or {}).get("api_server") or "off").strip().lower()
    except Exception:
        return "off"
    return "inline" if value == "inline" else "off"


def goal_max_turns(adapter: Any = None) -> int:
    """``goals.max_turns`` for an inline goal, matching the gateway's own turn budget.

    Prefers ``GatewayRunner._goal_max_turns_from_config`` (gateway/run_goals.py) so a profile's
    override resolves exactly as it does for a gateway turn; falls back to reading the config.
    """
    from hermes_cli.goals import DEFAULT_MAX_TURNS

    runner_helper = getattr(getattr(adapter, "gateway_runner", None), "_goal_max_turns_from_config", None)
    if runner_helper is not None:
        try:
            return int(runner_helper() or DEFAULT_MAX_TURNS)
        except Exception:
            logger.debug("goal inline: runner max_turns lookup failed", exc_info=True)
    try:
        from hermes_cli.config import load_config

        return int((load_config().get("goals") or {}).get("max_turns", DEFAULT_MAX_TURNS) or DEFAULT_MAX_TURNS)
    except Exception:
        return DEFAULT_MAX_TURNS


def _goal_command_arg(message: Any) -> Optional[str]:
    """The argument of a ``/goal`` command message, else None (also for multimodal content)."""
    if not isinstance(message, str):
        return None
    text = message.strip()
    if text == GOAL_COMMAND_PREFIX:
        return ""
    if text.startswith(GOAL_COMMAND_PREFIX + " ") or text.startswith(GOAL_COMMAND_PREFIX + "\n"):
        return text[len(GOAL_COMMAND_PREFIX):].strip()
    return None


async def _in_executor(fn: Callable[[], Any]) -> Any:
    """Run a blocking goal call (the judge is an HTTP call) off the loop with the caller's contextvars."""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(None, functools.partial(ctx.run, fn))


def _turn_failed(result: Any) -> bool:
    if not isinstance(result, dict):
        return True
    return bool(result.get("failed") or result.get("interrupted") or result.get("partial"))


def make_goal_run_agent(adapter: Any) -> Optional[Callable[..., Awaitable[tuple]]]:
    """A drop-in for ``adapter._run_agent`` that drives the goal loop, or None when the option is off."""
    if api_server_goal_mode() != "inline":
        return None

    async def run_agent(**run_kwargs: Any) -> tuple:
        from hermes_cli import goal_verifier, goals
        from hermes_cli.goal_command import dispatch_goal_command

        session_id = run_kwargs.get("session_id")
        if not session_id:
            return await adapter._run_agent(**run_kwargs)
        stream = run_kwargs.get("stream_delta_callback")

        def emit(text: str) -> None:
            if stream is not None and text:
                try:
                    stream(text)
                except Exception:
                    logger.debug("goal inline: stream callback failed", exc_info=True)

        max_turns = goal_max_turns(adapter)
        mgr = goals.GoalManager(session_id=session_id, default_max_turns=max_turns)
        notes: list[str] = []
        arg = _goal_command_arg(run_kwargs.get("user_message"))
        if arg is not None:
            # The last user message the MODEL has seen, not this request: the ``/goal <text>``
            # request text itself always contains the goal, so passing it made every goal of
            # re-paste length kick with the already-seen pointer and never the goal text.
            seen_message = goals.last_user_message_content(run_kwargs.get("conversation_history"))
            cmd = await _in_executor(lambda: dispatch_goal_command(
                mgr, arg, authorize_gate=lambda: "Quality gates cannot be added over the API server.",
                last_user_message=seen_message))
            notes.append(cmd.output)
            emit(cmd.output + "\n\n")
            if not (cmd.kickoff and cmd.prompt):
                return {"final_response": cmd.output, "completed": True, "messages": [],
                        "session_id": session_id, "goal_command": True}, {}
            run_kwargs = dict(run_kwargs, user_message=cmd.prompt)
        else:
            # goals.owner_gate: the request text is the owner speaking (a continuation below never
            # re-enters here — this runner drives those turns itself). A "go" releases the loop,
            # anything else pauses it, both before this turn runs.
            if goals.owner_gate_enabled() and mgr.has_goal():
                await _in_executor(lambda: mgr.on_owner_message(run_kwargs.get("user_message")))
            if not mgr.is_active():
                return await adapter._run_agent(**run_kwargs)

        # Only the streaming door passes its own ``agent_ref`` (it interrupts the turn through the
        # list). A non-streaming request has none, so without this the verifier judge below got
        # ``parent_agent=None`` and fell back to the LLM judge on every turn.
        if not isinstance(run_kwargs.get("agent_ref"), list):
            run_kwargs = dict(run_kwargs, agent_ref=[None])
        # With a session authority the turn runs as the canonical gateway turn and the request only
        # observes it, so ``agent_ref`` is never filled (it must stay empty: a disconnect uses it to
        # interrupt, and the canonical turn deliberately outlives the request). ``turn_agent_ref`` is
        # the observer-side identity of that agent. Only the verifier judge needs it, so the default
        # judge path passes no new kwarg at all.
        turn_agent_ref: Optional[list] = None
        if goal_verifier.judge_mode() == "verifier":
            turn_agent_ref = [None]
            run_kwargs = dict(run_kwargs, turn_agent_ref=turn_agent_ref)

        # goals.resume_on_start: each turn of this request is marked as running while an active
        # goal drives it, so a process that dies mid-turn leaves the marker the next gateway start
        # resumes from — this platform's runs are outside the gateway's own resume_pending path.
        from hermes_cli.goal_restart import note_goal_turn_end, note_goal_turn_start

        async def run_marked_turn(**kwargs: Any) -> tuple:
            sid = kwargs.get("session_id") or session_id
            await _in_executor(lambda: note_goal_turn_start(sid, "api_server"))
            turn = None
            try:
                turn = await adapter._run_agent(**kwargs)
                return turn
            finally:
                _res = turn[0] if isinstance(turn, tuple) and turn else None
                await _in_executor(lambda: note_goal_turn_end(sid, _res))

        responses: list[str] = []
        result, usage = await run_marked_turn(**run_kwargs)
        while True:
            final = (result.get("final_response") if isinstance(result, dict) else "") or ""
            responses.append(final)
            session_id = (result.get("session_id") if isinstance(result, dict) else None) or session_id
            if _turn_failed(result):
                break
            mgr = goals.GoalManager(session_id=session_id, default_max_turns=max_turns)
            if not mgr.is_active():
                break
            # The agent the just-finished turn ran on, which the verifier judge needs as the child's
            # parent: ``turn_agent_ref`` on the authority path, else ``agent_ref[0]`` (the direct
            # path fills both).
            _turn_agent = turn_agent_ref[0] if turn_agent_ref else None
            if _turn_agent is None:
                _ref = run_kwargs.get("agent_ref")
                _turn_agent = _ref[0] if isinstance(_ref, list) and _ref else None
            # goals.limits: ``result`` is the envelope of the turn just finished above.
            _tool_calls = goals.count_turn_tool_calls(result)
            decision = await _in_executor(lambda: mgr.evaluate_after_turn(
                final, user_initiated=True, parent_agent=_turn_agent, tool_calls=_tool_calls))
            message = decision.get("message") or ""
            if message:
                notes.append(message)
                emit("\n\n" + message + "\n\n")
            prompt = decision.get("continuation_prompt") or ""
            if not decision.get("should_continue") or not prompt:
                break
            history = await adapter._conversation_history_for_session(session_id)
            run_kwargs = dict(run_kwargs, user_message=prompt, conversation_history=history,
                              session_id=session_id)
            result, usage = await run_marked_turn(**run_kwargs)

        if isinstance(result, dict):
            result = dict(result)
            body = "\n\n".join(r for r in responses if r)
            result["final_response"] = "\n\n".join(p for p in (notes[0] if arg is not None else "", body,
                                                              notes[-1] if notes and (arg is None or len(notes) > 1) else "") if p)
            result["goal_turns"] = len(responses)
        return result, usage

    return run_agent
