"""Thinking-loop nudge (opt-in, ``agent.thinking_loop_nudge``).

A model that keeps repeating the same reasoning without a tool call or a new answer gets one nudge
row so that it changes its approach (max 2 per turn). Reduced port of fork-mining finding
8be10f2a5cc3: only the detector; no progressive summarization. The result depends only on the
message text, so the history bytes are stable.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

THINKING_LOOP_NUDGE = (
    "You've been repeating the same thoughts without making progress. "
    "Try a different approach or take action instead of continuing to think."
)
MAX_THINKING_LOOP_NUDGES = 2

_INTER_WINDOW = 3
_INTER_OVERLAP = 0.65
_INTRA_OVERLAP = 0.5
_CONSECUTIVE_REQUIRED = 2
_NGRAM = 4
_RECURRING_STARTERS = (
    "actually, thinking about", "but wait", "let me reconsider", "let me try",
    "actually, i'm overcomplicating", "actually, let me step back", "i'm realizing this approach",
)
_THINK_BLOCK_RE = re.compile(
    r"<(think|thinking|thought|reasoning|REASONING_SCRATCHPAD)>(.*?)</\1>", re.DOTALL | re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")


def thinking_loop_nudge_enabled(config: Optional[dict[str, Any]] = None) -> bool:
    if config is None:
        try:
            from hermes_cli.config import load_config_readonly
            config = load_config_readonly()
        except Exception as exc:  # health: allow BLE001 -- best-effort fork boundary: a failure falls back to the documented default and never breaks the turn
            logger.debug("agent.thinking_loop_nudge unreadable; off: %s", exc)
            return False
    agent_cfg = config.get("agent") if isinstance(config, dict) else None
    return isinstance(agent_cfg, dict) and agent_cfg.get("thinking_loop_nudge") is True


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _word_ngrams(text: str) -> set:
    words = _WORD_RE.findall(text.lower())
    return {" ".join(words[i:i + _NGRAM]) for i in range(len(words) - _NGRAM + 1)}


def _reasoning_of(msg: dict) -> Optional[str]:
    """Structured ``reasoning`` / ``reasoning_content``, else the text of inline think blocks."""
    for key in ("reasoning", "reasoning_content"):
        value = msg.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    content = msg.get("content")
    if isinstance(content, str):
        blocks = [m.group(2).strip() for m in _THINK_BLOCK_RE.finditer(content) if m.group(2).strip()]
        if blocks:
            return "\n\n".join(blocks)
    return None


def _repeats_inside(reasoning: str) -> bool:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", reasoning) if p.strip()]
    if len(paragraphs) < _CONSECUTIVE_REQUIRED:
        return False
    grams = [g for g in (_word_ngrams(p) for p in paragraphs) if g]
    run = 0
    for prev, cur in zip(grams, grams[1:]):
        run = run + 1 if _jaccard(prev, cur) >= _INTRA_OVERLAP else 0
        if run >= _CONSECUTIVE_REQUIRED:
            return True
    lowered = [p.lower() for p in paragraphs]
    return any(sum(p.startswith(s) for p in lowered) >= 2 for s in _RECURRING_STARTERS)


def _visible_text(msg: dict) -> str:
    content = msg.get("content")
    return _THINK_BLOCK_RE.sub("", content).strip() if isinstance(content, str) else ""


def _repeats_across(assistants: list[dict]) -> bool:
    """Recent reasoning-only assistant rows (no tool call, no visible text) that overlap their predecessor."""
    candidates = [
        m for m in reversed(assistants) if not m.get("tool_calls") and not _visible_text(m) and _reasoning_of(m)
    ][:_INTER_WINDOW]
    run = 0
    for cur, prev in zip(candidates, candidates[1:]):
        a = set(_WORD_RE.findall(_reasoning_of(cur).lower()))
        b = set(_WORD_RE.findall(_reasoning_of(prev).lower()))
        run = run + 1 if _jaccard(a, b) >= _INTER_OVERLAP else 0
        if run >= _CONSECUTIVE_REQUIRED - 1:
            return True
    return False


def thinking_loop_nudges_this_turn(messages: Any) -> int:
    """Nudge rows after the turn's real user row."""
    count = 0
    for msg in reversed(messages or ()):
        if isinstance(msg, dict) and msg.get("role") == "user":
            if msg.get("content") != THINKING_LOOP_NUDGE:
                break
            count += 1
    return count


def build_thinking_loop_nudge(current_message: Any, messages: Any) -> Optional[str]:
    """The nudge text when ``current_message`` (the reply not yet in ``messages``) repeats its reasoning, else None."""
    if not isinstance(current_message, dict) or current_message.get("tool_calls"):
        return None
    if thinking_loop_nudges_this_turn(messages) >= MAX_THINKING_LOOP_NUDGES:
        return None
    reasoning = _reasoning_of(current_message)
    if reasoning and _repeats_inside(reasoning):
        return THINKING_LOOP_NUDGE
    assistants = [m for m in (messages or ()) if isinstance(m, dict) and m.get("role") == "assistant"]
    return THINKING_LOOP_NUDGE if _repeats_across(assistants + [current_message]) else None


__all__ = [
    "MAX_THINKING_LOOP_NUDGES", "THINKING_LOOP_NUDGE", "build_thinking_loop_nudge",
    "thinking_loop_nudge_enabled", "thinking_loop_nudges_this_turn",
]
