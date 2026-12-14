"""Read-only verifier judge for the goal loop (opt-in via ``goals.judge.mode: verifier``).

The LLM judge in :mod:`hermes_cli.goals` rates the worker's own last message. A worker that
reports success convincingly is therefore rated done even when nothing landed on disk. The
verifier instead launches a fresh-context leaf child with read toolsets only, so it re-runs the
goal's check against the real state.

``run_verifier`` returns the same 5-tuple as :func:`hermes_cli.goals.judge_goal`, or ``None`` when
no verdict could be obtained (no bound parent, launch error, timeout, unparsable answer). ``None``
means the caller keeps the existing LLM judge; a verifier failure never yields ``done``.

``goals.judge.verifier_fallback: none`` turns that fallback off: the caller then treats ``None`` as
a judge failure and continues, so an unavailable verifier can never be waved through by a judge
that only reads the worker's claim.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import Any, Optional

logger = logging.getLogger(__name__)

VERIFIER_TOOLSETS: tuple[str, ...] = ("file", "terminal")
VERIFIER_READ_TOOLS: set[str] = {"read_file", "search_files", "terminal"}

DEFAULT_VERIFIER_TIMEOUT = 300.0

VERIFIER_SYSTEM = (
    "You are the independent completion verifier for an autonomous agent's goal loop. You have a "
    "fresh context: the worker's conversation is not yours, and you have read-only tools.\n\n"
    "Your job is to decide whether the goal is ACTUALLY satisfied in the real state of the system, "
    "not whether the worker says so.\n\n"
    "Rules:\n"
    "1. Run the goal's own check yourself. Read the files, list the directories, run the test or "
    "command the goal names, and look at the exit code and the output.\n"
    "2. Use read-only commands only. Do not create, edit, move or delete anything. Do not install, "
    "start, stop or restart anything. Do not commit or push.\n"
    "3. Never treat the worker's report as proof. A claim without observed evidence is not done.\n"
    "4. If you cannot observe the evidence, answer 'continue' and name what is missing.\n"
    "5. Answer 'blocked' only when the goal cannot be satisfied as stated.\n\n"
    "Answer with exactly one JSON object and nothing else:\n"
    '{"verdict": "done|continue|blocked", "reason": "what you observed, with the evidence"}'
)

VERIFIER_GOAL_TEMPLATE = """Verify whether this goal is satisfied in the real state of the system.

GOAL:
{goal}
{contract_block}
The worker's last message is claimed, unverified context. Check the state yourself:

WORKER CLAIM:
{last_response}

Inspect the system with your read-only tools, then answer with the single JSON object."""

_MAX_GOAL_CHARS = 16_000
_MAX_CLAIM_CHARS = 4_000


def judge_mode() -> str:
    """Resolve ``goals.judge.mode``; anything but ``"verifier"`` means the LLM judge."""
    try:
        from hermes_cli.config import load_config

        mode = ((load_config().get("goals") or {}).get("judge") or {}).get("mode")
        if isinstance(mode, str) and mode.strip().lower() == "verifier":
            return "verifier"
    except (AttributeError, TypeError) as exc:
        logger.debug("goal verifier: config read failed (%s) — using the llm judge", exc)
    return "llm"


def verifier_fallback() -> str:
    """Resolve ``goals.judge.verifier_fallback``; ``none`` fails closed instead of asking the LLM."""
    try:
        from hermes_cli.config import load_config

        value = ((load_config().get("goals") or {}).get("judge") or {}).get("verifier_fallback")
        if isinstance(value, str) and value.strip().lower() == "none":
            return "none"
    except (AttributeError, TypeError) as exc:
        logger.debug("goal verifier: config read failed (%s) — using the llm fallback", exc)
    return "llm"


def verifier_subgoals_enabled() -> bool:
    """``goals.judge.verifier_subgoals``: hand /subgoal criteria to the verifier child (default off)."""
    try:
        from hermes_cli.config import load_config

        value = ((load_config().get("goals") or {}).get("judge") or {}).get("verifier_subgoals")
        return value is True or (isinstance(value, str) and value.strip().lower() in {"true", "1", "yes", "on"})
    except (AttributeError, TypeError) as exc:
        logger.debug("goal verifier: config read failed (%s) — no subgoals for the verifier", exc)
        return False


def _verifier_model_pin() -> tuple[Optional[str], str]:
    """``(provider, model)`` for the verifier child. ``(None, "")`` keeps the delegation config."""
    try:
        from hermes_cli.config import load_config

        cfg = load_config()
        judge = (cfg.get("goals") or {}).get("judge") or {}
        provider = str(judge.get("verifier_provider") or "").strip()
        if not provider:
            return None, ""
        model = str(judge.get("verifier_model") or "").strip()
        if not model:
            model = str(((cfg.get("auxiliary") or {}).get("goal_judge") or {}).get("model") or "").strip()
        return provider, model
    except (AttributeError, TypeError) as exc:
        logger.debug("goal verifier: config read failed (%s) — no model pin", exc)
        return None, ""


def _verifier_toolsets(parent: Any) -> tuple[str, ...]:
    """``VERIFIER_TOOLSETS`` narrowed to what the parent has; a child may never gain reach."""
    enabled = getattr(parent, "enabled_toolsets", None)
    if not isinstance(enabled, (list, tuple, set, frozenset)):
        return VERIFIER_TOOLSETS
    return tuple(name for name in VERIFIER_TOOLSETS if name in set(enabled))


def _truncate(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 3] + "..."


def run_verifier(
    goal: str,
    last_response: str,
    *,
    contract_text: str = "",
    timeout: Optional[float] = None,
    service: Any = None,
    parent_agent: Any = None,
) -> Optional[tuple[str, str, bool, Optional[dict[str, Any]], bool]]:
    """Judge the goal with a fresh-context read-only child.

    Returns ``judge_goal``'s ``(verdict, reason, parse_failed, wait_directive, transport_failed)``,
    or ``None`` when the verifier produced no usable verdict and the caller should fall back.

    ``parent_agent`` is the agent of the finished turn. Every goal loop judges AFTER the turn, so
    the contextvar ``bind_subagent_parent`` sets around ``run_conversation`` is already unwound and
    the bound parent is None there; the caller therefore hands its turn agent in and the child is
    launched inside a fresh binding of it.
    """
    if not goal.strip() or not last_response.strip():
        return None
    if timeout is None:
        timeout = DEFAULT_VERIFIER_TIMEOUT

    from agent.subagent_lifecycle import (
        SubagentLaunchRequest,
        SubagentLifecycleError,
        SubagentLifecycleService,
        bind_subagent_parent,
        get_active_subagent_parent,
    )

    parent = parent_agent if parent_agent is not None else get_active_subagent_parent()
    # The service resolves the parent through the contextvar, so a handed-in parent only reaches it
    # inside this binding; with the bound parent (old behavior) the scope is already correct.
    launch_scope = (bind_subagent_parent(parent_agent) if parent_agent is not None
                    else nullcontext())
    if service is None:
        if parent is None:
            logger.info("goal verifier: no bound parent session — falling back to the llm judge")
            return None
        service = SubagentLifecycleService(get_active_subagent_parent)

    toolsets = _verifier_toolsets(parent)
    if not toolsets:
        logger.info("goal verifier: parent grants no read toolsets — falling back to the llm judge")
        return None

    pin_provider, pin_model = _verifier_model_pin()
    logger.info("goal verifier: model=%s provider=%s", pin_model or "(delegation default)",
                pin_provider or "(delegation default)")
    contract_block = f"\nCOMPLETION CRITERIA:\n{_truncate(contract_text, 2500)}\n" if contract_text.strip() else ""
    request = SubagentLaunchRequest(
        goal=_truncate(
            VERIFIER_GOAL_TEMPLATE.format(
                goal=_truncate(goal, 2000),
                contract_block=contract_block,
                last_response=_truncate(last_response, _MAX_CLAIM_CHARS),
            ),
            _MAX_GOAL_CHARS,
        ),
        context=VERIFIER_SYSTEM,
        role="leaf",
        allowed_toolsets=toolsets,
        # Toolsets alone cannot express "read only": toolset ``file`` also carries write_file and
        # patch. The dispatch whitelist is what actually keeps the verifier from touching the state
        # it is meant to observe.
        read_only_tools=tuple(sorted(VERIFIER_READ_TOOLS)),
        **({"provider": pin_provider, "model": pin_model} if pin_provider else {}),
    )

    try:
        with launch_scope:
            handle = service.launch(request)
            terminal = service.wait(handle, timeout_seconds=timeout)
            if not getattr(terminal, "completed", False):
                logger.info("goal verifier: child did not finish within %ss — falling back", timeout)
                return None
            summary = getattr(service.result(handle), "summary", None) or ""
    except (SubagentLifecycleError, OSError, RuntimeError, TimeoutError) as exc:
        logger.info("goal verifier: run failed (%s: %s) — falling back", type(exc).__name__, exc)
        return None

    from hermes_cli.goals import _parse_judge_response

    verdict, reason, parse_failed, wait_directive = _parse_judge_response(summary)
    if parse_failed:
        logger.info("goal verifier: child gave no parsable verdict — falling back")
        return None
    # A read-only verifier cannot own a wait barrier (it holds no session or pid of its own).
    if verdict == "wait":
        verdict, wait_directive = "continue", None
    logger.info("goal verifier: verdict=%s reason=%s", verdict, _truncate(reason, 120))
    return verdict, f"verifier: {reason}", False, wait_directive, False
