"""Memory governance hooks: ``transform_memory_context``, ``pre_memory_write``, ``post_memory_write``.

Without a registered ``pre_memory_write`` / ``transform_memory_context`` handler every function here is a
pass-through. Once a governor is registered, abstention, a malformed result or a raising callback fails
closed (the write is blocked / the native entries are left out of the prompt snapshot).
Hooks run outside the file lock, so a callback can never hold or re-enter it.
"""

import logging
from typing import Any, Callable, Optional

logger = logging.getLogger("tools.memory_tool")

_BLOCKED = {"success": False, "error": "Memory write blocked because a governance plugin failed."}
_ALLOW = {"allow", "pass"}


def _hooks():
    from hermes_cli.plugins import has_hook, invoke_hook  # health: allow PLC0415 -- hermes_cli.plugins imports tools at load
    return has_hook, invoke_hook


def governed_entries(store, target: str, entries: list[str]) -> list[str]:
    """Entries for the frozen prompt snapshot after ``transform_memory_context`` (live state untouched)."""
    try:
        has_hook, invoke_hook = _hooks()
        if not has_hook("transform_memory_context"):
            return list(entries)
        results = invoke_hook("transform_memory_context", _propagate_callback_errors=True, target=target,
                              entries=tuple(entries), char_limit=store._char_limit(target))
    except Exception:
        logger.warning("Memory context governance failed for %s; omitting native entries", target, exc_info=True)
        return []
    from tools.memory_tool_store import ENTRY_DELIMITER  # health: allow PLC0415 -- the store imports this module
    transform: Optional[list[str]] = None
    allowed = invalid = False
    for result in results:
        if isinstance(result, dict):
            if str(result.get("action") or "").strip().lower() in _ALLOW:
                allowed = True
            else:
                invalid = True
        elif isinstance(result, (list, tuple)) and all(isinstance(e, str) for e in result):
            kept = [e.strip() for e in result if e.strip()]
            if len(ENTRY_DELIMITER.join(kept)) > store._char_limit(target):
                invalid = True
            elif transform is None:
                transform = kept
        else:
            invalid = True
    if invalid:
        logger.warning("Memory context governance returned an invalid result for %s; omitting native entries", target)
        return []
    if transform is not None:
        return transform
    if allowed:
        return list(entries)
    logger.warning("Memory context governance returned no decision for %s; omitting native entries", target)
    return []


def _decide(results: list[Any], store, target: str) -> tuple[Optional[dict], dict, bool]:
    """``(early_response, transform_fields, decided)`` from all pre_memory_write results.
    Priority: block, invalid, skip, first transform, explicit allow."""
    block = skip = transform = None
    allowed = invalid = False
    for result in results:
        if not isinstance(result, dict):
            invalid = True
            continue
        directive = str(result.get("action") or "").strip().lower()
        if directive in {"block", "reject"}:
            block = block or result
            continue
        if directive == "skip":
            skip = skip or result
            continue
        allowed = allowed or directive in _ALLOW
        fields = {k: result[k] for k in ("content", "old_text", "operations") if k in result}
        ok = all(isinstance(v, str) for k, v in fields.items() if k != "operations") and (
            "operations" not in fields
            or (isinstance(fields["operations"], list) and all(isinstance(o, dict) for o in fields["operations"])))
        if not ok:
            invalid = True
        elif fields:
            transform = transform or fields
        elif directive not in _ALLOW:
            invalid = True
    if block is not None:
        response = block.get("response")
        return (response if isinstance(response, dict) else
                {"success": False, "error": str(block.get("message") or "Memory write blocked by plugin.")}), {}, True
    if invalid:
        return dict(_BLOCKED), {}, True
    if skip is not None:
        response = skip.get("response")
        handled = dict(response) if isinstance(response, dict) else store._success_response(
            target, str(skip.get("message") or "Memory write handled by plugin."))
        return {**handled, "native_write": False, "handled_by_plugin": True}, {}, True
    if transform is not None:
        return None, transform, True
    return None, {}, allowed


def run_governed(store, action: str, target: str, content: Optional[str], old_text: Optional[str],
                 operations: Optional[list], write: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """Run ``pre_memory_write``, call ``write(content, old_text, operations)`` and, on success,
    emit ``post_memory_write``. With no governor registered this only calls ``write``."""
    try:
        has_hook, invoke_hook = _hooks()
        pre = has_hook("pre_memory_write")
        post = has_hook("post_memory_write")
    except Exception:  # health: allow BLE001 -- a broken plugin registry must not block a native write
        logger.warning("Memory governance hook lookup failed; writing without hooks", exc_info=True)
        pre = post = False
    if not pre and not post:
        return write(content, old_text, operations)
    payload = {"action": action, "target": target, "content": content, "old_text": old_text,
               "operations": [dict(o) if isinstance(o, dict) else o for o in operations] if operations else operations}
    if pre:
        if operations and not all(isinstance(o, dict) for o in operations):
            return {"success": False, "error": "operations must contain only objects."}
        try:
            results = invoke_hook("pre_memory_write", _propagate_callback_errors=True, **payload,
                                  entries=tuple(store._entries_for(target)), char_limit=store._char_limit(target))
        except Exception:
            logger.warning("Memory write governance failed; blocking %s on %s", action, target, exc_info=True)
            return dict(_BLOCKED)
        early, fields, decided = _decide(results, store, target)
        if early is not None:
            return early
        if not decided:
            logger.warning("Memory write governance returned no decision; blocking %s on %s", action, target)
            return dict(_BLOCKED)
        payload.update(fields)
    result = write(payload["content"], payload["old_text"], payload["operations"])
    if post and result.get("success"):
        try:
            invoke_hook("post_memory_write", **payload, entries=tuple(store._entries_for(target)),
                        char_count=store._char_count(target))
        except Exception:
            logger.debug("post_memory_write failed", exc_info=True)
    return result
