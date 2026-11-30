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
        from hermes_cli import goals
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

        mgr = goals.GoalManager(session_id=session_id)
        notes: list[str] = []
        arg = _goal_command_arg(run_kwargs.get("user_message"))
        if arg is not None:
            cmd = await _in_executor(lambda: dispatch_goal_command(
                mgr, arg, authorize_gate=lambda: "Quality gates cannot be added over the API server.",
                last_user_message=run_kwargs.get("user_message")))
            notes.append(cmd.output)
            emit(cmd.output + "\n\n")
            if not (cmd.kickoff and cmd.prompt):
                return {"final_response": cmd.output, "completed": True, "messages": [],
                        "session_id": session_id, "goal_command": True}, {}
            run_kwargs = dict(run_kwargs, user_message=cmd.prompt)
        elif not mgr.is_active():
            return await adapter._run_agent(**run_kwargs)

        responses: list[str] = []
        result, usage = await adapter._run_agent(**run_kwargs)
        while True:
            final = (result.get("final_response") if isinstance(result, dict) else "") or ""
            responses.append(final)
            session_id = (result.get("session_id") if isinstance(result, dict) else None) or session_id
            if _turn_failed(result):
                break
            mgr = goals.GoalManager(session_id=session_id)
            if not mgr.is_active():
                break
            # ``agent_ref[0]`` is the agent the just-finished turn ran on (the streaming door passes
            # the list so it can interrupt); the verifier judge needs it as the child's parent.
            _ref = run_kwargs.get("agent_ref")
            _turn_agent = _ref[0] if isinstance(_ref, list) and _ref else None
            decision = await _in_executor(lambda: mgr.evaluate_after_turn(
                final, user_initiated=True, parent_agent=_turn_agent))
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
            result, usage = await adapter._run_agent(**run_kwargs)

        if isinstance(result, dict):
            result = dict(result)
            body = "\n\n".join(r for r in responses if r)
            result["final_response"] = "\n\n".join(p for p in (notes[0] if arg is not None else "", body,
                                                              notes[-1] if notes and (arg is None or len(notes) > 1) else "") if p)
            result["goal_turns"] = len(responses)
        return result, usage

    return run_agent
