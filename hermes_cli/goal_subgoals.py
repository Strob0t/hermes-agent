"""Structured subgoals: ONE list that carries both the user's extra criteria and the goal items.

A subgoal with a ``check`` is judged alone (goals.multi item path). A subgoal without a ``check`` is
an extra criterion: it goes into the whole-goal judge, the item judges and the continuation prompts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

ITEM_STATUSES = ("open", "done", "blocked", "owner", "waiting")
WAIT_TRIGGERS = ("at", "file", "job", "item")


@dataclass
class Subgoal:
    """One subgoal. ``status`` is open | done | blocked | owner | waiting; only the judge sets ``done``."""
    text: str
    id: str = ""
    check: str = ""
    status: str = "open"
    last_verdict: Optional[str] = None
    last_reason: str = ""
    done_at: float = 0.0
    # The worker's own last step/evidence/next report (goal_progress). Not a verdict.
    last_progress: dict[str, str] = field(default_factory=dict)
    # A decision the owner must make (goal_decision); the loop goes on with the other items.
    decision: dict[str, Any] = field(default_factory=dict)
    # goal_wait: the reason and the one wake trigger of a ``waiting`` item.
    wait: dict[str, Any] = field(default_factory=dict)

    def is_checked(self) -> bool:
        return bool(self.check)

    def is_open(self) -> bool:
        return self.status == "open"

    def is_plain(self) -> bool:
        """True when only ``text`` is set, so it can be stored as a plain string."""
        return self == Subgoal(text=self.text)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_stored(self) -> Any:
        return self.text if self.is_plain() else self.to_dict()

    @classmethod
    def from_stored(cls, data: Any) -> Optional[Subgoal]:
        """Load a plain string, a stored dict, or an old ``items`` row; None when it has no text."""
        if isinstance(data, str):
            text = data.strip()
            return cls(text=text) if text else None
        if not isinstance(data, dict):
            return None
        text = str(data.get("text") or "").strip()
        if not text:
            return None
        status = str(data.get("status") or "open").strip().lower()
        raw_progress = data.get("last_progress")
        raw_decision = data.get("decision")
        raw_wait = data.get("wait")
        return cls(
            text=text,
            id=str(data.get("id") or "").strip(),
            check=str(data.get("check") or "").strip(),
            status=status if status in ITEM_STATUSES else "open",
            last_verdict=data.get("last_verdict"),
            last_reason=str(data.get("last_reason") or ""),
            done_at=float(data.get("done_at") or 0.0),
            last_progress=({str(k): str(v) for k, v in raw_progress.items()}
                           if isinstance(raw_progress, dict) else {}),
            decision=(raw_decision if isinstance(raw_decision, dict) else {}),
            wait=(raw_wait if isinstance(raw_wait, dict) else {}),
        )

    def render_line(self) -> str:
        check = f" — check: {self.check}" if self.check else ""
        reason = f" ({self.last_reason})" if self.last_reason and self.status != "done" else ""
        decision = ""
        if self.decision and self.status == "owner":
            opts = ", ".join(self.decision.get("options") or [])
            decision = (f" [decision: {self.decision.get('question', '')}"
                        + (f" (options: {opts})" if opts else "")
                        + (f" recommendation: {self.decision.get('recommendation', '')}"
                           if self.decision.get("recommendation") else "")
                        + "]")
        if self.wait and self.status == "waiting":
            trigger = " ".join(f"{k}={self.wait[k]}" for k in (*WAIT_TRIGGERS, "regex") if k in self.wait)
            decision = f" [wait: {trigger}]"
        return f"- [{self.status}] {self.id}: {self.text}{check}{reason}{decision}"


def load_subgoals(raw_subgoals: Any, raw_items: Any) -> list[Subgoal]:
    """Subgoals from a stored row: the ``subgoals`` entries first, then old ``items`` rows."""
    loaded = [Subgoal.from_stored(v) for v in (raw_subgoals if isinstance(raw_subgoals, list) else [])]
    loaded += [Subgoal.from_stored(v) for v in (raw_items if isinstance(raw_items, list) else [])
               if isinstance(v, dict) and str(v.get("id") or "").strip()]
    return [s for s in loaded if s is not None]


def subgoal_texts(state: Any) -> list[str]:
    """The texts of all subgoals of a goal state, in list order."""
    return [s.text for s in state.subgoals]


def subgoal_items(state: Any) -> list[dict[str, Any]]:
    """All subgoals of a goal state as frontend-safe rows, in list order.

    A subgoal without a check is an extra criterion: its status stays ``open`` and its id
    is empty. ``decision`` is the stored owner decision or ``None``.
    """
    return [
        {
            "id": s.id if s.is_checked() else "",
            "text": s.text,
            "check": s.check,
            "status": s.status if s.is_checked() else "open",
            "decision": dict(s.decision) if s.decision else None,
        }
        for s in state.subgoals
    ]
