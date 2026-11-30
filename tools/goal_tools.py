"""Model-facing goal tools (opt-in ``goals.agent_tools``), toolset ``goals``.

The ``/goal`` slash command is the owner's surface; these tools are the worker's. Both act on the
same :class:`hermes_cli.goals.GoalManager` state for the session of the call, so ``/goal items``
shows what the model wrote and the goal loop judges exactly those items.

The tools manage goal ITEMS, which only ``goals.multi`` judges and carries into the continuation
prompt, so every one of them refuses while that key is off. ``check_fn`` reads
``goals.agent_tools``: with it false the tools are never offered to the model at all.
"""

from __future__ import annotations

from typing import Any, Optional

from tools.registry import no_cache_check_fn, registry, tool_error


@no_cache_check_fn
def check_goal_tools_enabled() -> bool:
    """``goals.agent_tools``: without it the goal tools are not offered."""
    from hermes_cli.goals import agent_tools_enabled

    return agent_tools_enabled()


GOAL_SET_SCHEMA = {
    "name": "goal_set",
    "description": (
        "Record the goals you are going to work on, each with one falsifiable check of the "
        "content (evidence, command output, file state) that a judge can examine later. Call it "
        "before the goal work. An id that already exists is re-scoped; a judge-confirmed id is "
        "refused. Returns the full item list."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goals": {
                "type": "array",
                "description": "The goal items; one entry per item.",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "short stable id, e.g. g1"},
                        "text": {"type": "string", "description": "the goal item in one sentence"},
                        "check": {
                            "type": "string",
                            "description": ("one falsifiable check of the content that the judge "
                                            "can examine at claim time"),
                        },
                    },
                    "required": ["id", "text", "check"],
                },
            },
        },
        "required": ["goals"],
    },
}

GOAL_STATUS_SCHEMA = {
    "name": "goal_status",
    "description": (
        "Read the live goal state: the session goal, its status and turn budget, and every goal "
        "item with its check, status, last judge verdict and reason, and your last recorded "
        "progress. Call it when you are unsure what is still open."
    ),
    "parameters": {"type": "object", "properties": {}},
}

GOAL_PROGRESS_SCHEMA = {
    "name": "goal_progress",
    "description": (
        "Record the last completed step of one goal item, its evidence and the next step. This is "
        "a report, not a completion: only the judge marks an item done."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "the item id from goal_set, e.g. g1"},
            "step": {"type": "string", "description": "the last completed step"},
            "evidence": {"type": "string",
                         "description": "evidence for the step (command, output, file, value)"},
            "next": {"type": "string", "description": "the next step"},
        },
        "required": ["goal_id", "step", "next"],
    },
}


def _manager(session_id: Optional[str]):
    """The GoalManager for the session of this call, or an error text when the keys are off."""
    from hermes_cli.goals import AGENT_TOOLS_NEED_MULTI, GoalManager, multi_enabled

    if not multi_enabled():
        return None, AGENT_TOOLS_NEED_MULTI
    return GoalManager(session_id=str(session_id or "")), None


def _items_report(mgr) -> str:
    return f"{mgr.status_line()}\n\n{mgr.render_items()}"


def goal_set(goals: Any, session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    entries = []
    for raw in goals if isinstance(goals, list) else []:
        if not isinstance(raw, dict):
            return tool_error("each goals entry must be an object with id, text and check")
        item_id, text = str(raw.get("id") or "").strip(), str(raw.get("text") or "").strip()
        if not item_id or not text:
            return tool_error("each goals entry needs a non-empty id and text")
        entries.append((item_id, text, str(raw.get("check") or "").strip()))
    if not entries:
        return tool_error("goal_set needs at least one goal with an id, a text and a check")

    from hermes_cli.goals import _DERIVED_GOAL_CHARS, _truncate

    if not mgr.has_goal():
        # The session goal is the context the item judge sees; derive it from the items so the
        # model does not have to repeat itself, and so /goal shows an owner-readable objective.
        mgr.set(_truncate("; ".join(text for _id, text, _check in entries), _DERIVED_GOAL_CHARS))
    added, rescoped = [], []
    for item_id, text, check in entries:
        try:
            if mgr.item(item_id) is None:
                mgr.add_item(item_id, text, check)
                added.append(item_id)
            else:
                mgr.update_item(item_id, text, check)
                rescoped.append(item_id)
        except (ValueError, KeyError, RuntimeError) as exc:
            return tool_error(f"{item_id}: {exc}")
    note = ", ".join(part for part in (
        f"added {', '.join(added)}" if added else "",
        f"re-scoped {', '.join(rescoped)}" if rescoped else "") if part)
    return f"Goal items recorded ({note}).\n\n{_items_report(mgr)}"


def goal_status(session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    if not mgr.has_goal():
        return "No goal is set for this session. Use goal_set first."
    lines = [_items_report(mgr)]
    for item in mgr.state.items:
        detail = [f"{item.id}: status {item.status}", f"check: {item.check or '(none)'}"]
        if item.last_verdict:
            detail.append(f"last judge verdict: {item.last_verdict}")
        if item.last_reason:
            detail.append(f"last judge reason: {item.last_reason}")
        if progress := item.last_progress:
            detail.append("your last progress: "
                          + "; ".join(f"{key}: {progress[key]}"
                                      for key in ("step", "evidence", "next", "at")
                                      if progress.get(key)))
        lines.append(" | ".join(detail))
    return "\n".join(lines)


def goal_progress(goal_id: str, step: str, next_step: str, evidence: str = "",
                  session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    if not str(next_step or "").strip():
        return tool_error("goal_progress needs step and next")
    try:
        item = mgr.set_item_progress(goal_id, step, evidence, next_step)
    except (KeyError, ValueError, RuntimeError) as exc:
        return tool_error(str(exc))
    return (f"Progress of {item.id} recorded. It is shown in goal_status and stays with the item "
            "until you report the next step. Only a judged claim makes the item done.")


registry.register(
    name="goal_set", toolset="goals", schema=GOAL_SET_SCHEMA, check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_set(args.get("goals"), session_id=kw.get("session_id")),
    emoji="🎯")

registry.register(
    name="goal_status", toolset="goals", schema=GOAL_STATUS_SCHEMA,
    check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_status(session_id=kw.get("session_id")),
    emoji="📋")

registry.register(
    name="goal_progress", toolset="goals", schema=GOAL_PROGRESS_SCHEMA,
    check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_progress(
        str(args.get("goal_id") or ""), str(args.get("step") or ""), str(args.get("next") or ""),
        evidence=str(args.get("evidence") or ""), session_id=kw.get("session_id")),
    emoji="📍")
