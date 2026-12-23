"""Startup status steps the fork changed, separate from the gateway startup coordinator: the redaction
status line, and the first published state with a drain marker already present."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress
from typing import Any

from gateway import drain_control

logger = logging.getLogger("gateway.run")


def log_redaction_status() -> None:
    """Warn prominently when redaction is opted out; the redactor snapshots its state at import time,
    so this line is the source of truth for the process lifetime."""
    with suppress(Exception):
        # Redaction status: ON by default (#17691).
        from agent.redact import redaction_flag_enabled

        raw = os.getenv("HERMES_REDACT_SECRETS", "true")
        if redaction_flag_enabled(raw):
            logger.info(
                "Secret redaction: ENABLED (tool output, logs, and chat "
                "responses are scrubbed before delivery)"
            )
        else:
            logger.warning(
                "Secret redaction: DISABLED (HERMES_REDACT_SECRETS=%s). API keys and tokens may appear "
                "verbatim in chat output, session JSONs, and logs. Set security.redact_secrets: true "
                "in config.yaml to re-enable.", raw,
            )


async def drain_marker_at_start() -> bool:
    """Whether a drain marker is already present. The drain watcher only starts after startup restore has
    admitted the queued inbound, so such a marker must gate those turns and the first published state itself."""
    return await asyncio.to_thread(drain_control.drain_requested)


def publish_first_state(runner: Any, drain_at_start: bool) -> None:
    """Enter the external drain, or publish the serving state."""
    if drain_at_start:
        runner._enter_external_drain()
        return
    # A boot that could not start every configured platform is not a normal run: stamp ``degraded``
    # so ``gateway status`` / /api/status / the health snapshot surface it, instead of only a log
    # line next to "Gateway running with N platform(s)".
    runner._update_runtime_status(runner._serving_state())
