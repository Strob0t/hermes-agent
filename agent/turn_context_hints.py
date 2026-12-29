"""Fork helpers of ``agent.turn_context``: durable-text match, skills hint, context-fill warning."""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


def matches_durable_text(content: Any, durable_text: Optional[Callable[[], Any]]) -> bool:
    """True when *content* equals the text that ``durable_text`` returns; a None callable or text never matches."""
    if durable_text is None:
        return False
    text = durable_text()
    return text is not None and content == text


def _skills_retrieval_hint(agent: Any, user_message: Any) -> str:
    """Short opt-in hint: the top-k BM25 skills for this turn's user message.

    Rides the user-message injection channel ( => ``api_content`` sidecar only): never the
    stored message, never the system prompt, so the skill index there stays byte-identical
    and the prompt cache prefix is stable. Settings were snapshotted at agent init
    (``agent._skills_retrieval_enabled`` / ``_top_k``); no config read happens here."""
    if not getattr(agent, "_skills_retrieval_enabled", False):
        return ""
    if not isinstance(user_message, str) or not user_message.strip():
        return ""
    top_k = agent._skills_retrieval_top_k  # apply_retrieval_settings sets it with the enabled flag
    try:
        from agent.skill_retrieval import retrieve_skills
        hits = retrieve_skills(user_message, top_k)
    except Exception as exc:  # health: allow BLE001 -- best-effort fork boundary: a failure falls back to the documented default and never breaks the turn
        logger.debug("skills retrieval hint failed: %s", exc)
        return ""
    if not hits:
        return ""
    lines = [
        "[Relevant skills — load with skill_view(name) if one applies]",
        *(f"- {hit.name}: {hit.description}" for hit in hits),
    ]
    return "\n".join(lines)


def add_skills_retrieval_hint(agent: Any, user_message: Any, context: str) -> str:
    """*context* with the skills hint of this turn after it; unchanged when there is no hint."""
    hint = _skills_retrieval_hint(agent, user_message)
    if not hint:
        return context
    return context + "\n\n" + hint if context else hint


def maybe_emit_context_fill_warning(agent: Any) -> bool:
    """Opt-in (``compression.warning_enabled``): emit one ``warn`` status per compression cycle when
    the prompt tokens reach ``compression.warning_threshold`` of the window. The fired state is keyed
    to the engine's ``compression_count``, so a compaction re-arms it. Nothing enters the messages."""
    if not getattr(agent, "_context_warning_enabled", False):
        return False
    # agent_init sets the four _context_warning*/_context_fill* fields together; ContextEngine
    # declares the token fields, so past the opt-in gate every read is a declared one.
    engine = agent.context_compressor
    try:
        tokens = max(0, int(engine.last_prompt_tokens or 0))
        length = int(engine.context_length or 0)
        cycle = int(engine.compression_count or 0)
        threshold = float(agent._context_warning_threshold or 0.0)
    except (TypeError, ValueError):
        return False
    if length <= 0 or threshold <= 0 or tokens / length < threshold:
        return False
    if agent._context_fill_warning_cycle == cycle:
        return False
    agent._context_fill_warning_cycle = cycle
    message = str(agent._context_warning_message or "").strip() or (
        "Context is getting high. Save important progress before continuing.")
    agent._emit_warning(f"Context {tokens / length * 100:.0f}% full. {message}")
    return True
