"""memory-audit plugin: an append-only audit trail of built-in memory writes.

Registers only ``post_memory_write`` (an observer, so it can never block or change a write). Each line
holds the action, target, a sha256 of the written text and a timestamp; the text itself is never stored.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any

from hermes_constants import get_hermes_home

logger = logging.getLogger(__name__)

_lock = threading.Lock()


def _digest(payload: dict[str, Any]) -> str:
    parts = [payload.get("content") or "", payload.get("old_text") or ""]
    for op in payload.get("operations") or []:
        if isinstance(op, dict):
            parts += [str(op.get("action") or ""), str(op.get("content") or ""), str(op.get("old_text") or "")]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _on_post_memory_write(action: str = "", target: str = "", **payload: Any) -> None:
    line = json.dumps({"ts": time.time(), "action": action, "target": target, "sha256": _digest(payload)})
    path = get_hermes_home() / "logs" / "memory-audit.jsonl"
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        logger.warning("memory-audit: cannot append to %s", path, exc_info=True)


def register(ctx) -> None:
    ctx.register_hook("post_memory_write", _on_post_memory_write)
