"""Recover tool calls that a model wrote as text (opt-in, ``agent.recover_text_tool_calls``).

Some models answer with ``<tool_call>{"name": ..., "arguments": {...}}</tool_call>`` in the content and
no native ``tool_calls``. The parsing is ``extract_tool_calls_from_text`` of the ACP bridge; this module
only maps the flat ``{"name", "arguments"}`` body to the ``{"function": {...}}`` shape that it reads, and
keeps a call only when its name is a known tool. Call ids come from the call text, so the history is stable.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def recover_text_tool_calls_enabled() -> bool:
    try:
        from hermes_cli.config import load_config_readonly
        agent_cfg = load_config_readonly().get("agent")
    except Exception as exc:  # health: allow BLE001 -- best-effort fork boundary: a failure falls back to the documented default and never breaks the turn
        logger.debug("agent.recover_text_tool_calls unreadable; off: %s", exc)
        return False
    return isinstance(agent_cfg, dict) and agent_cfg.get("recover_text_tool_calls") is True


def _wrap_flat_block(match: Any) -> str:
    try:
        obj = json.loads(match.group(1))
    except ValueError:
        return match.group(0)
    if not isinstance(obj, dict) or "function" in obj or not isinstance(obj.get("name"), str):
        return match.group(0)
    arguments = obj.get("arguments", {})
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    call_id = "text_call_" + hashlib.sha256(match.group(1).encode("utf-8")).hexdigest()[:12]
    body = {"id": call_id, "type": "function", "function": {"name": obj["name"].strip(), "arguments": arguments}}
    return "<tool_call>" + json.dumps(body, ensure_ascii=False) + "</tool_call>"


def recover_tool_calls(content: Any, valid_tool_names: Any) -> tuple[list, str]:
    """``(tool_calls, remaining_text)``; no call when the text has none or a name is not a known tool."""
    if not isinstance(content, str) or "<tool_call>" not in content or not valid_tool_names:
        return [], content if isinstance(content, str) else ""
    # The bridge loads the full openai package; at import time that stops the gateway loop.
    from agent.acp_openai_bridge import TOOL_CALL_BLOCK_RE, extract_tool_calls_from_text
    wrapped = TOOL_CALL_BLOCK_RE.sub(_wrap_flat_block, content)
    calls, cleaned = extract_tool_calls_from_text(wrapped)
    if not calls or any(call.function.name not in valid_tool_names for call in calls):
        return [], content
    return calls, cleaned


__all__ = ["recover_text_tool_calls_enabled", "recover_tool_calls"]
