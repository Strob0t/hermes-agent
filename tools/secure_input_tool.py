"""``request_secure_input``: ask the user's UI for a secret without the model seeing it.

The tool returns an opaque ``secret_ref``; the terminal tool consumes it as ``stdin_secret_ref`` or
``env_secret_refs`` (local backend, foreground). Off unless ``security.secure_input.enabled``.
"""
from __future__ import annotations

import json
import logging
from typing import Callable

from approval.context import get_current_session_key
from agent.secure_input_broker import SecretBrokerError, register_secret, secure_input_enabled
from tools.registry import registry

logger = logging.getLogger(__name__)

_secure_input_callback: Callable[[str, str, dict], str] | None = None


def set_secure_input_callback(callback) -> None:
    """Register the UI callback ``(purpose, prompt, metadata) -> value``; its value goes only to the broker."""
    global _secure_input_callback
    _secure_input_callback = callback


def check_secure_input_requirements() -> bool:
    return _secure_input_callback is not None and secure_input_enabled()


def _current_session_key() -> str:
    return get_current_session_key(default="")


def _fail(error: str) -> str:
    return json.dumps({"success": False, "error": error}, ensure_ascii=False)


def request_secure_input(*, purpose: str, title: str = "Secure input required", ttl_seconds: int = 600) -> str:
    if _secure_input_callback is None or not secure_input_enabled():
        return _fail("No secure input UI is available in this session. Ask the user to run the command themselves.")
    purpose = str(purpose or "").strip() or "secure_input"
    title = str(title or "").strip() or "Secure input required"
    metadata = {"mode": "session_ref", "purpose": purpose, "title": title, "ttl_seconds": ttl_seconds}
    try:
        value = _secure_input_callback(purpose, title, metadata)
        info = register_secret(value, purpose=purpose, session_key=_current_session_key(), ttl_seconds=ttl_seconds)
    except SecretBrokerError as exc:
        return _fail(str(exc))
    except Exception:  # health: allow BLE001 -- UI callback boundary; no exc_info: the capture error text could carry the value
        logger.debug("secure input capture failed")
        return _fail("secure input capture failed")
    return json.dumps({
        "success": True, **info,
        "message": "Secret captured. The value was not shown to you; pass secret_ref to the terminal tool "
                   "(stdin_secret_ref or env_secret_refs).",
    }, ensure_ascii=False)


REQUEST_SECURE_INPUT_SCHEMA = {
    "name": "request_secure_input",
    "description": (
        "Ask the user to enter a password, token or API key in a masked prompt. The value bypasses you: it is "
        "held in memory only, and you get an opaque secret_ref for the terminal tool (stdin_secret_ref or "
        "env_secret_refs; local backend, foreground). A ref works once, in this session, until its TTL ends. "
        "Use this instead of asking the user to paste a secret into chat."),
    "parameters": {
        "type": "object",
        "properties": {
            "purpose": {"type": "string", "description": "Short machine-readable purpose, e.g. github_token."},
            "title": {"type": "string", "description": "Prompt title shown to the user."},
            "ttl_seconds": {"type": "integer", "minimum": 1, "default": 600,
                            "description": "How long the ref stays usable; capped at 3600."},
        },
        "required": ["purpose"],
    },
}


def _handle_request_secure_input(args, **kw):
    return request_secure_input(
        purpose=args.get("purpose", ""), title=args.get("title", ""), ttl_seconds=args.get("ttl_seconds", 600))


registry.register(
    name="request_secure_input",
    toolset="secure_input",
    schema=REQUEST_SECURE_INPUT_SCHEMA,
    handler=_handle_request_secure_input,
    check_fn=check_secure_input_requirements,
    emoji="🔐",
)
