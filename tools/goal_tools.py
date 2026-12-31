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

from tools.registry import no_cache_check_fn, registry, tool_error, tool_result


@no_cache_check_fn
def check_goal_tools_enabled() -> bool:
    """``goals.agent_tools``: without it the goal tools are not offered."""
    from hermes_cli.goals import agent_tools_enabled  # health: allow PLC0415 -- lazy import: breaks an import cycle and keeps the module off the startup path

    return agent_tools_enabled()


GOAL_SET_SCHEMA = {
    "name": "goal_set",
    "description": (
        "Record the goals you are going to work on, each with one falsifiable check. The check "
        "examines the content (evidence, command output, file state); a judge examines it later. "
        "Call it before the goal work. An id that already exists is re-scoped; a judge-confirmed id is "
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
        "Read the live goal state: the session goal and every goal item. You get the session goal "
        "with its status and turn budget, and every goal item with its check, status, last judge "
        "verdict and reason, and your last recorded progress. Call it when you are unsure what is "
        "still open."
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


_CLAIM_CHECK_ITEM_SCHEMA = {
    "type": "object",
    "description": "one verification command you actually ran for this goal item",
    "properties": {
        "command": {"type": "string",
                    "description": "the shell command you ran, e.g. grep -qx READY ready.txt"},
        "result": {"type": "string", "enum": ["passed", "failed", "not-run"],
                   "description": "passed only if the command succeeded; a failed check rejects the claim"},
        "exitCode": {"type": "integer",
                     "description": "the command's exit code; 0 for a passed check, omit for not-run"},
        "explanation": {"type": "string",
                        "description": "use instead of command for a manual check you cannot script"},
    },
    "required": ["result"],
}

_CLAIM_CRITERION_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "criterion": {"type": "string", "description": "one acceptance criterion in a short phrase"},
        "evidence": {"type": "array", "items": {"type": "string"},
                     "description": "at least one concrete evidence string for this criterion"},
    },
    "required": ["criterion", "evidence"],
}

GOAL_CLAIM_SCHEMA = {
    "name": "goal_claim",
    "description": (
        "Submit a structured completion claim for ONE goal item. A judge checks it against the "
        "item's own check and only the judge marks the item done. The claim needs real evidence: "
        "at least one criterion with an evidence string, or one check with result passed. A failed "
        "check rejects the claim before the judge is asked. goal_id is top-level, not inside claim, "
        'e.g. claim={"summary": "wrote the file", "checks": [{"command": "grep -qx READY f", '
        '"result": "passed", "exitCode": 0}]}.'
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "the item id from goal_set, e.g. g1"},
            "claim": {
                "type": "object",
                "description": ("structured completion claim. Minimal valid form: "
                                '{"summary": "...", "checks": [{"command": "...", '
                                '"result": "passed", "exitCode": 0}]}'),
                "properties": {
                    "summary": {"type": "string",
                                "description": "one line on what you did to finish this item"},
                    "criteria": {"type": "array", "items": _CLAIM_CRITERION_ITEM_SCHEMA},
                    "checks": {"type": "array", "items": _CLAIM_CHECK_ITEM_SCHEMA},
                    "changedFiles": {"type": "array", "items": {"type": "string"}},
                    "knownLimitations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["summary"],
            },
        },
        "required": ["goal_id", "claim"],
    },
}


def _manager(session_id: Optional[str]):
    """The GoalManager for the session of this call, or an error text when the keys are off."""
    # health: allow PLC0415 -- the goal modules cost ~55 ms at registry import; only a goal tool call needs them
    from hermes_cli.goals import AGENT_TOOLS_NEED_MULTI, GoalManager, goal_max_turns, multi_enabled

    if not multi_enabled():
        return None, AGENT_TOOLS_NEED_MULTI
    return GoalManager(session_id=str(session_id or ""), default_max_turns=goal_max_turns()), None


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

    from hermes_cli.goals import _DERIVED_GOAL_CHARS, _truncate  # health: allow PLC0415 -- lazy import: breaks an import cycle and keeps the module off the startup path

    new_goal = not mgr.has_goal()
    if new_goal:
        # The session goal is the context the item judge sees; derive it from the items so the
        # model does not have to repeat itself, and so /goal shows an owner-readable objective.
        mgr.set(_truncate("; ".join(text for _id, text, _check in entries), _DERIVED_GOAL_CHARS), join=True)
    added, rescoped = [], []
    for item_id, text, check in entries:
        try:
            if mgr.item(item_id) is None:
                mgr.add_item(item_id, text, check)
                added.append(item_id)
            else:
                mgr.update_item(item_id, text, check)
                rescoped.append(item_id)
                mgr.reopen_answered(item_id)
        except (ValueError, KeyError, RuntimeError) as exc:
            return tool_error(f"{item_id}: {exc}")
    note = ", ".join(part for part in (
        f"added {', '.join(added)}" if added else "",
        f"re-scoped {', '.join(rescoped)}" if rescoped else "") if part)
    # goals.owner_gate: a new goal or a new id was parked on the gate by set()/add_item(); a
    # re-scope of known ids must not take back a go the owner already gave.
    from hermes_cli.goals import AWAITING_GO_TOOL_NOTE, owner_gate_enabled  # health: allow PLC0415 -- lazy import: breaks an import cycle and keeps the module off the startup path

    if owner_gate_enabled() and (new_goal or added):
        return tool_result(
            message=f"Goal items recorded ({note}).\n\n{_items_report(mgr)}\n\n{AWAITING_GO_TOOL_NOTE}")
    return tool_result(message=f"Goal items recorded ({note}).\n\n{_items_report(mgr)}")


def goal_status(session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    if not mgr.has_goal():
        return tool_result(message="No goal is set for this session. Use goal_set first.")
    lines = [_items_report(mgr)]
    for item in mgr.state.checked_subgoals():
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
    return tool_result(message="\n".join(lines))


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
    return tool_result(
        message=(f"Progress of {item.id} recorded. It is shown in goal_status and stays with the item "
                 "until you report the next step. Only a judged claim makes the item done."))


GOAL_DECISION_SCHEMA = {
    "name": "goal_decision",
    "description": (
        "Record an owner decision a goal is waiting for. Give the options and your recommendation, "
        "so the loop keeps going with the other goals while this one waits. The goal_id is the item "
        "that waits for the decision; an owner decision is never judged and is listed as waiting."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "the item id from goal_set that waits"},
            "question": {"type": "string", "description": "the decision, in the owner's language"},
            "options": {"type": "array", "items": {"type": "string"},
                        "description": "the options the owner can pick from"},
            "recommendation": {"type": "string",
                              "description": "your recommendation, with the evidence you found"},
        },
        "required": ["goal_id", "question"],
    },
}

GOAL_BLOCK_SCHEMA = {
    "name": "goal_block",
    "description": (
        "Mark a goal blocked by a hard wall that stays: the reason and what you tried. Accepted only "
        "when the same obstacle stays for several rounds; hard work is no blocker. For a wait on a "
        "time, a file, a job or another goal use goal_wait. A blocked goal needs the owner; the loop "
        "keeps going with the others."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "the item id from goal_set"},
            "reason": {"type": "string",
                       "description": "the obstacle and what you tried (required)"},
        },
        "required": ["goal_id", "reason"],
    },
}


GOAL_WAIT_SCHEMA = {
    "name": "goal_wait",
    "description": (
        "Park a goal until one wake trigger fires. The loop keeps going with the other goals. "
        "The goal opens again by itself when the trigger fires; it does not need the owner. Give "
        "exactly one trigger: at (epoch seconds), file (the path exists; optional regex the file "
        "must match), job (a job id whose END line is in the job log) or item (another goal id "
        "that must be done)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal_id": {"type": "string", "description": "the item id from goal_set that waits"},
            "reason": {"type": "string", "description": "what the goal waits for (required)"},
            "trigger": {
                "type": "object",
                "description": "exactly one of at, file, job, item",
                "properties": {
                    "at": {"type": "number", "description": "epoch time in seconds"},
                    "file": {"type": "string", "description": "path that must exist"},
                    "regex": {"type": "string", "description": "with file: a regex the file must match"},
                    "job": {"type": "string", "description": "job id: line \\tEND\\ttask=<id> in the job log"},
                    "item": {"type": "string", "description": "another goal id that must be done"},
                },
            },
        },
        "required": ["goal_id", "reason", "trigger"],
    },
}


def goal_decision(goal_id: str, question: str, options: Any = None, recommendation: str = "",
                  session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    try:
        item = mgr.set_item_decision(goal_id, question,
                                     [str(o) for o in (options or []) if isinstance(o, str)],
                                     recommendation)
    except (KeyError, ValueError, RuntimeError) as exc:
        return tool_error(str(exc))
    opts = ", ".join(item.decision.get("options") or [])
    return tool_result(message=(
        f"Decision recorded on {item.id}: {item.decision.get('question', '')}"
        + (f" (options: {opts})" if opts else "")
        + (f", recommendation: {item.decision.get('recommendation', '')}"
           if item.decision.get("recommendation") else "")
        + ". It is shown in goal_status as an open decision and the loop keeps going with the "
        "other goals."))


def goal_block(goal_id: str, reason: str, session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    try:
        item = mgr.set_item_blocked(goal_id, reason)
    except (KeyError, ValueError, RuntimeError) as exc:
        return tool_error(str(exc))
    return tool_result(
        message=(f"Goal {item.id} marked blocked: {reason}. It is listed as waiting and the loop keeps "
                 "going with the other goals."))


def goal_wait(goal_id: str, reason: str, trigger: Any, session_id: Optional[str] = None) -> str:
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)
    try:
        item = mgr.set_item_waiting(goal_id, reason, trigger)
    except (KeyError, ValueError, RuntimeError) as exc:
        return tool_error(str(exc))
    trig = ", ".join(f"{k}={v}" for k, v in item.wait.items() if k != "reason")
    return tool_result(
        message=(f"Goal {item.id} waits ({trig}): {item.wait.get('reason', '')}. It opens again when "
                 "the trigger fires; the loop keeps going with the other goals."))


def goal_claim(goal_id: str, claim: Any, session_id: Optional[str] = None,
               parent_agent: Any = None) -> str:
    """Validate the claim, then judge the item against its own check with the claim as evidence."""
    mgr, refusal = _manager(session_id)
    if refusal is not None:
        return tool_error(refusal)

    from hermes_cli.goal_claim import ClaimError, serialize_completion_claim  # health: allow PLC0415 -- lazy import: breaks an import cycle and keeps the module off the startup path

    try:
        evidence_text = serialize_completion_claim(claim)
    except ClaimError as exc:
        return tool_error(f"claim rejected: {exc}")
    # A failed check is rejected inside serialize_completion_claim, and a claim with no evidence
    # string and no passed check is rejected there too. So the judge is only asked for real claims.

    try:
        result = mgr.judge_item_claim(str(goal_id or "").strip(), evidence_text,
                                      parent_agent=parent_agent)
    except (KeyError, ValueError, RuntimeError) as exc:
        return tool_error(str(exc))
    item = result["item"]
    if result["done"]:
        return tool_result(
            message=(f"Goal {item.id} confirmed by the judge ({result['verdict']}). It stays done. "
                     f"Reason: {result['reason']}"))
    return tool_result(message=f"not confirmed: {result['reason']}")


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

registry.register(
    name="goal_claim", toolset="goals", schema=GOAL_CLAIM_SCHEMA,
    check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_claim(
        str(args.get("goal_id") or ""), args.get("claim"),
        session_id=kw.get("session_id"), parent_agent=kw.get("parent_agent")),
    emoji="✅")

registry.register(
    name="goal_decision", toolset="goals", schema=GOAL_DECISION_SCHEMA,
    check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_decision(
        str(args.get("goal_id") or ""), str(args.get("question") or ""),
        options=args.get("options"), recommendation=str(args.get("recommendation") or ""),
        session_id=kw.get("session_id")),
    emoji="🤔")

registry.register(
    name="goal_block", toolset="goals", schema=GOAL_BLOCK_SCHEMA,
    check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_block(
        str(args.get("goal_id") or ""), str(args.get("reason") or ""),
        session_id=kw.get("session_id")),
    emoji="🚧")

registry.register(
    name="goal_wait", toolset="goals", schema=GOAL_WAIT_SCHEMA,
    check_fn=check_goal_tools_enabled,
    handler=lambda args, **kw: goal_wait(
        str(args.get("goal_id") or ""), str(args.get("reason") or ""), args.get("trigger"),
        session_id=kw.get("session_id")),
    emoji="⏳")
