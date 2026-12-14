"""Goal-item logic of ``GoalManager`` (goals.multi): item edits, owner decisions, item judging."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Optional

from hermes_cli.goal_contract import GoalContract
from hermes_cli.goal_settings import owner_gate_enabled
from hermes_cli.goal_subgoals import ITEM_STATUSES, Subgoal
from hermes_cli.goal_text import _decision, _relayable_reason, _truncate
from hermes_time import safe_strftime

if TYPE_CHECKING:
    from hermes_cli.goals import GoalState

GoalItem = Subgoal

# goals.agent_tools: cap on one stored goal_progress field, so a verbose worker report cannot
# grow state_meta without bound.
_ITEM_PROGRESS_FIELD_CHARS = 500


class GoalItemsMixin:
    """Item methods of ``GoalManager``; they use its ``_state``, ``_save`` and judge helpers."""

    if TYPE_CHECKING:  # attributes the host class provides
        _budget_pause: Any
        _judge_failure_pause: Any
        _judge_target: Any
        _limit_pause: Any
        _park_on_background: Any
        _pause_decision: Any
        _record_judge_failures: Any
        _require_goal: Any
        _save: Any
        _state: Any
        await_go: Any
        next_continuation_prompt: Any

    # --- goals.multi goal items ---------------------------------------
    # Small, stable surface: the model-facing tools call exactly these.

    def add_item(self, item_id: str, text: str, check: str = "") -> GoalItem:
        """Append a goal item; raises ``ValueError`` on a duplicate id or empty id/text."""
        state = self._require_goal()
        item_id = (item_id or "").strip()
        text = (text or "").strip()
        if not item_id:
            raise ValueError("goal item id is empty")
        if not text:
            raise ValueError("goal item text is empty")
        if (existing := self.item(item_id)) is not None:
            # A done item is judge-confirmed: re-adding its id would silently reopen verified work.
            if existing.status == "done":
                raise ValueError(f"goal item {item_id} is already done (judge-confirmed) — "
                                 "use a different id")
            raise ValueError(f"goal item {item_id} already exists")
        item = GoalItem(id=item_id, text=text, check=(check or "").strip())
        state.subgoals.append(item)
        # goals.owner_gate: the goal list the owner approved just changed, so the new list needs
        # its own go before the loop may work on it. Without the key nothing moves here.
        if owner_gate_enabled():
            self.await_go()
        else:
            self._save()
        return item

    def remove_item(self, item_id: str) -> GoalItem:
        """Remove a goal item by id. Returns it; raises ``KeyError`` when it is unknown."""
        state = self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        state.subgoals.remove(item)
        self._save()
        return item

    def item(self, item_id: str) -> Optional[GoalItem]:
        if self._state is None:
            return None
        item_id = str(item_id or "").strip()
        return next((i for i in self._state.checked_subgoals() if i.id == item_id), None)

    def open_items(self) -> list[GoalItem]:
        return self._state.open_items() if self._state is not None else []

    def set_item_status(self, item_id: str, status: str, reason: str = "") -> GoalItem:
        """Set an item's status; raises ``KeyError``/``ValueError`` on an unknown id or status."""
        self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        status = str(status or "").strip().lower()
        if status not in ITEM_STATUSES:
            raise ValueError(f"unknown goal item status {status!r} (use {'|'.join(ITEM_STATUSES)})")
        item.status = status
        item.last_reason = (reason or "").strip()
        if status == "done":
            item.last_verdict = "done"
            item.done_at = item.done_at or time.time()
        self._save()
        return item

    def set_item_progress(self, item_id: str, step: str, evidence: str = "", next_step: str = "") -> GoalItem:
        """Store the worker's own progress report on an item (``goals.agent_tools``).

        This is a report, not a verdict: the status is untouched, so only the judge marks done.
        """
        self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        step = (step or "").strip()
        if not step:
            raise ValueError("goal item progress step is empty")
        item.last_progress = {
            "step": _truncate(step, _ITEM_PROGRESS_FIELD_CHARS),
            "evidence": _truncate((evidence or "").strip(), _ITEM_PROGRESS_FIELD_CHARS),
            "next": _truncate((next_step or "").strip(), _ITEM_PROGRESS_FIELD_CHARS),
            "at": safe_strftime(datetime.now(tz=UTC).astimezone(), "%Y-%m-%d %H:%M:%S %Z"),
        }
        self._save()
        return item

    def reopen_answered(self, item_id: str) -> bool:
        """Set an ``owner`` item whose decision exists back to ``open``; the decision stays."""
        item = self.item(item_id)
        if item is None or item.status != "owner" or not item.decision:
            return False
        item.status = "open"
        self._save()
        return True

    def update_item(self, item_id: str, text: str = "", check: str = "") -> GoalItem:
        """Re-scope an OPEN item's text and/or check; a done item is refused like ``add_item``."""
        self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        if item.status == "done":
            raise ValueError(f"goal item {item.id} is already done (judge-confirmed) — use a different id")
        if text := (text or "").strip():
            item.text = text
        if check := (check or "").strip():
            item.check = check
        self._save()
        return item

    def render_items(self) -> str:
        """Public helper for the /goal item slash command."""
        if self._state is None:
            return "(no active goal)"
        return self._state.render_items_block() or (
            "(no goal items — use /goal item add <id> <text> -- check: <check> to add one)")

    def _item_contract(self, state: GoalState, item: GoalItem) -> GoalContract:
        """The judged contract for one item: its own check is the verification surface, the session
        goal is context only, so a done item cannot be carried by the goal's other evidence."""
        base = state.contract if state.has_contract() else GoalContract()
        return GoalContract(
            outcome=item.text,
            verification=item.check or base.verification,
            constraints=base.constraints,
            boundaries=base.boundaries,
            stop_when=base.stop_when,
        )

    def set_item_decision(self, item_id: str, question: str, options: list[str] | None = None,
                          recommendation: str = "") -> GoalItem:
        """Mark an item as waiting on an owner decision, storing the decision on it (goals.agent_tools)."""
        self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        if item.status == "done":
            raise ValueError(f"goal item {item.id} is already done (judge-confirmed)")
        item.status = "owner"
        item.last_reason = (question or "").strip()
        item.decision = {
            "question": (question or "").strip(),
            "options": [str(o).strip() for o in (options or []) if str(o).strip()],
            "recommendation": (recommendation or "").strip(),
        }
        self._save()
        return item

    def set_item_blocked(self, item_id: str, reason: str) -> GoalItem:
        """Mark an item blocked by an obstacle that stays (goals.agent_tools)."""
        self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        if item.status == "done":
            raise ValueError(f"goal item {item.id} is already done (judge-confirmed)")
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("goal item block reason is empty")
        item.status = "blocked"
        item.last_reason = reason
        self._save()
        return item

    def _evaluate_items(
        self, state: GoalState, last_response: str, *,
        background_processes: Optional[list[dict[str, Any]]] = None,
        active_delegations: int = 0, parent_agent: Any = None,
        tool_calls: Optional[int] = None,
    ) -> dict[str, Any]:
        """goals.multi: judge every OPEN item against its own check, then decide for the session.

        Done items are skipped — the judge already confirmed them and they are never re-judged.
        The session goal completes only when no item is open and none needs the owner. The one turn
        of budget was already counted by the caller; several items do not cost several turns.
        """
        open_before = state.open_items()
        last_reason = ""
        parse_failed = transport_failed = False
        for item in open_before:
            # goal_decision / goal_block items are not the agent's to work on: they wait for the owner
            # or for an external obstacle, so the judge is not asked and they are not named as work in
            # the continuation prompt. The session pauses only once no item is left open.
            if item.status != "open":
                continue
            verdict, reason, item_parse_failed, _wait, item_transport_failed = self._judge_target(
                f"{item.text}\n\n(Part of the session goal: {state.goal})", last_response,
                contract=self._item_contract(state, item), subgoals=state.extra_criteria() or None,
                background_processes=background_processes,
                active_delegations=active_delegations, parent_agent=parent_agent,
            )
            # A read-only item judge owns no session or pid, so a wait verdict cannot park the loop
            # for it; it is simply "not done yet".
            if verdict == "wait":
                verdict = "continue"
            item.last_verdict = verdict
            item.last_reason = reason
            if verdict == "done":
                item.status = "done"
                item.done_at = time.time()
            elif verdict in ("blocked", "needs_user"):
                item.status = "blocked"
            last_reason = reason or last_reason
            parse_failed = parse_failed or item_parse_failed
            transport_failed = transport_failed or item_transport_failed

        self._record_judge_failures(state, parse_failed, transport_failed)
        open_items, owner_items = state.open_items(), state.owner_items()
        state.last_reason = last_reason

        if not open_items:
            if owner_items:
                ids = ", ".join(i.id for i in owner_items)
                state.last_verdict = "blocked"
                return self._pause_decision(
                    f"goal items need the owner: {ids}", "blocked", last_reason,
                    f"🚫 Goal paused — item(s) {ids} need the owner: {last_reason} "
                    "Re-scope with /goal item, or override with /goal resume.",
                )
            state.last_verdict = "done"
            state.status = "done"
            self._save()
            done_ids = ", ".join(i.id for i in state.checked_subgoals())
            return _decision("done", False, None, "done", last_reason,
                             f"✓ Goal achieved — every item done ({done_ids}): {last_reason}")

        state.last_verdict = "continue"
        if (failure_pause := self._judge_failure_pause(state, last_reason)) is not None:
            return failure_pause
        if (parked := self._park_on_background(state, background_processes, last_reason)) is not None:
            return parked
        if state.turns_used >= state.max_turns:
            return self._budget_pause(state, "continue", last_reason)
        # goals.limits: the item reason is this turn's rejection, so one stalled item list pauses
        # the session the same way a stalled single goal does.
        if (limit_pause := self._limit_pause(state, "continue", last_reason, tool_calls)) is not None:
            return limit_pause

        state.last_judge_reason = _relayable_reason(
            last_reason, parse_failed=parse_failed, transport_failed=transport_failed)
        self._save()
        open_ids = ", ".join(i.id for i in open_items)
        return _decision(
            "active", True, self.next_continuation_prompt(), "continue", last_reason,
            f"↻ Continuing toward goal ({state.turns_used}/{state.max_turns}) — "
            f"{len(open_items)} item(s) open ({open_ids}): {last_reason}",  # windows-footgun: ok
        )

    def judge_item_claim(self, item_id: str, claim_text: str, parent_agent: Any = None) -> dict[str, Any]:
        """Judge ONE item against its own check with *claim_text* as the response (goals.agent_tools).

        Same judge path as :meth:`evaluate_after_turn` for that item (verifier under
        ``goals.judge.mode: verifier``, honouring ``verifier_fallback``), but driven by the worker's
        structured claim instead of the end of its turn, and costing no turn of budget. Only a
        ``done`` verdict marks the item done; any other verdict stores the reason on the item AND as
        ``last_judge_reason``, so the next continuation prompt carries the rejection.

        Returns ``{"verdict", "reason", "done", "item"}``; raises ``KeyError``/``ValueError`` on an
        unknown or already-done item id.
        """
        state = self._require_goal()
        item = self.item(item_id)
        if item is None:
            raise KeyError(f"no goal item {str(item_id).strip()}")
        if item.status == "done":
            raise ValueError(f"goal item {item.id} is already done (judge-confirmed)")

        verdict, reason, parse_failed, _wait, transport_failed = self._judge_target(
            f"{item.text}\n\n(Part of the session goal: {state.goal})", claim_text,
            contract=self._item_contract(state, item), subgoals=state.extra_criteria() or None,
            parent_agent=parent_agent,
        )
        # A claim judge owns no session or pid, so a wait verdict cannot park anything here.
        if verdict == "wait":
            verdict = "continue"
        item.last_verdict = verdict
        item.last_reason = reason
        if verdict == "done":
            item.status = "done"
            item.done_at = time.time()
            state.last_judge_reason = ""
        else:
            self._record_judge_failures(state, parse_failed, transport_failed)
            state.last_reason = reason
            state.last_judge_reason = _relayable_reason(
                reason, parse_failed=parse_failed, transport_failed=transport_failed)
        self._save()
        return {"verdict": verdict, "reason": reason, "done": verdict == "done", "item": item}
