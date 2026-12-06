"""Small text helpers shared by the goal modules: truncation, relayed judge reasons, stall match."""

from __future__ import annotations

import re
from typing import Any, Optional

_RELAYED_JUDGE_FEEDBACK_CHARS = 2000
_UNRELAYABLE_REASON_PREFIXES = (
    "judge error", "judge did not run", "auxiliary client unavailable",
    "goal_judge auxiliary client unavailable", "empty response",
)

# Overlap of the smaller word set at which two judge reasons name the same obstacle. Mirrors the
# plugin's ``_similar`` shape (word tokens of 3+ characters), at the stricter ratio the fork uses so
# only a genuine reword counts as a repeat.
_STALL_SIMILARITY = 0.8
_REASON_WORD_RE = re.compile(r"[\w./-]{3,}")


def _truncate(text: str, limit: int) -> str:
    if not text:
        return ""
    return text if len(text) <= limit else text[:limit] + "… [truncated]"


def _decision(status, should_continue: bool, prompt: Optional[str], verdict: str, reason: str, message: str) -> dict[str, Any]:
    return {"status": status, "should_continue": should_continue, "continuation_prompt": prompt,
            "verdict": verdict, "reason": reason, "message": message}


def _relayable_reason(reason: Optional[str], *, parse_failed: bool = False, transport_failed: bool = False) -> str:
    """A judge reason that is real feedback, capped; empty for judge failures and placeholders."""
    if parse_failed or transport_failed:
        return ""
    text = (reason or "").strip()
    if not text or text.lower().startswith(_UNRELAYABLE_REASON_PREFIXES):
        return ""
    return text[:_RELAYED_JUDGE_FEEDBACK_CHARS]


def _similar_reason(a: str, b: str) -> bool:
    """Two judge reasons name the same obstacle: at least ``_STALL_SIMILARITY`` of the smaller
    word set is in the other. Empty on either side is never similar (nothing to repeat yet)."""
    wa = set(_REASON_WORD_RE.findall((a or "").lower()))
    wb = set(_REASON_WORD_RE.findall((b or "").lower()))
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= _STALL_SIMILARITY
