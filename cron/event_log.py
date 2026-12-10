"""Opt-in JSONL event log of cron ticks and one alert per stale one-shot (``cron.event_log``)."""

import json
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger("cron.scheduler")

EVENT_LOG_MAX_BYTES = 10 * 1024 * 1024
_STALE_ALERTED: set[str] = set()


def enabled() -> bool:
    from cron.jobs import _cron_config_number
    return bool(_cron_config_number("event_log", False, lambda raw: raw is True))


def _log_path():
    from hermes_constants import get_hermes_home
    return get_hermes_home() / "logs" / "cron-events.jsonl"


def log_event(event: str, **fields: Any) -> None:
    """Append one JSON line; rotate to ``.jsonl.1`` (one generation) past the size cap. Never raises."""
    try:
        from cron.jobs import _hermes_now
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > EVENT_LOG_MAX_BYTES:
            path.replace(path.with_suffix(".jsonl.1"))
        line = json.dumps({"ts": _hermes_now().isoformat(), "event": event, **fields}, default=str)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        logger.debug("cron event log write failed", exc_info=True)


def stale_oneshots(jobs: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Unfired one-shots past the grace window that will not catch up (``get_due_jobs`` retires them)."""
    from cron.jobs import ONESHOT_GRACE_SECONDS, _elapsed_seconds, _parse_aware
    from cron.missed_runs import job_catches_up
    stale = []
    for job in jobs:
        if (job.get("schedule") or {}).get("kind") != "once" or job.get("state") != "scheduled":
            continue
        if job.get("last_run_at") or job.get("run_claim") or job.get("fire_claim") or job_catches_up(job):
            continue
        due = _parse_aware(job.get("next_run_at")) if isinstance(job.get("next_run_at"), str) else None
        if due is not None and _elapsed_seconds(now, due) > ONESHOT_GRACE_SECONDS:
            stale.append(job)
    return stale


def alert_stale_oneshots(sched: Any, adapters: Any, loop: Any) -> None:
    """Log and deliver one alert per stale one-shot (once per process lifetime). Never raises."""
    try:
        from cron.jobs import load_jobs
        stale = stale_oneshots(load_jobs(), sched._hermes_now())
    except (OSError, ValueError, TypeError):
        logger.debug("stale one-shot scan failed", exc_info=True)
        return
    for job in stale:
        job_id = str(job.get("id"))
        if job_id in _STALE_ALERTED:
            continue
        _STALE_ALERTED.add(job_id)
        log_event("stale_oneshot_detected", job_id=job_id, name=job.get("name"),
                  next_run_at=job.get("next_run_at"))
        try:
            sched._deliver_result(
                job,
                f"Cron one-shot '{job.get('name') or job_id}' missed its time "
                f"({job.get('next_run_at')}) by more than the grace window. It will not fire. "
                "Re-create it if it is still needed.",
                adapters=adapters, loop=loop)
        except Exception:  # health: allow BLE001 -- best-effort alert; a failed send must not break the tick
            logger.debug("stale one-shot alert failed for %s", job_id, exc_info=True)

