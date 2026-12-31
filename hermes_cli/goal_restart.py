"""``goals.resume_on_start``: a goal turn a restart cut off gets exactly one continuation.

Hermes resumes a restart-interrupted session only for sessions in ``GatewayRunner._running_agents``
(``gateway/run_shutdown.py``, the pre-drain mark). An API-server run is not in
that map (``gateway/run_shutdown.py`` counts it separately as ``_active_api_run_count``), and a
local or authority turn settles as ``interrupted`` and is never replayed. So a goal loop that was
mid-turn when the process went down simply stops: the goal stays ``active`` with nobody driving it.

This module closes that gap for goal turns only:

1. ``note_goal_turn_start`` writes a marker into ``state_meta`` under ``goal:running:<session_id>``
   when a goal turn starts in one of the 4 goal loops, and only with an active goal. It carries the
   session id, the platform, this process's ``boot_id``, the start time and how many restart
   resumes this turn already had.
2. ``note_goal_turn_end`` removes the marker when the turn ends — on the normal path and on an
   exception after the turn. A turn the shutdown drain interrupted keeps it, as does a process
   that DIED mid-turn.
3. ``resume_interrupted_goals`` runs once per gateway start. Every marker of another boot whose goal
   is still active is a goal turn the restart cut off: it is claimed (one atomic ``state_meta``
   write, so a second scan queues nothing) and exactly one continuation is queued for that session
   through the continuation path the goal loop uses on that platform. At
   ``goals.max_restart_resumes`` the goal is paused instead, so a turn that keeps killing the
   process cannot restart-loop forever.

With the key off no marker is written and the scan returns 0 without reading anything.

``state_meta`` has no delete verb (``persistence/housekeeping/state_meta.py``), so "remove" is an
upsert to the empty string; an empty or unparseable value reads as no marker.

Runner contract of ``resume_interrupted_goals`` (implemented by ``GatewayGoalsMixin``):
``session_owned`` reads the runner's session store, slot and admissions; ``_queue_goal_restart_continuation(session_id, platform, prompt)``
queues the one continuation and reports whether it did.
"""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import time
from typing import Any, Optional

from persistence.core.errors import PersistenceError

logger = logging.getLogger(__name__)

MARKER_PREFIX = "goal:running:"
RESTART_LIMIT_REASON = "restart limit"
DRAIN_EXIT_REASON = "interrupted_by_system(gateway_shutdown)"
DEFAULT_MAX_RESTART_RESUMES = 3
_LIVE_STATUSES = frozenset({"queued", "started"})

# Identity of THIS process start. A marker carrying it belongs to a live turn of this process (or to
# a resume this process just claimed) and is never resumed; any other value is a process that died.
_BOOT_ID = secrets.token_hex(16)


def boot_id() -> str:
    """The ``boot_id`` of this process, fixed at import."""
    return _BOOT_ID


def resume_on_start_enabled() -> bool:
    """``goals.resume_on_start``: write markers and scan them at gateway start."""
    from hermes_cli.goals import _as_bool, _goals_option

    return _goals_option("resume_on_start", False, _as_bool)


def max_restart_resumes() -> int:
    """``goals.max_restart_resumes``; garbage and non-positive values fall back to the default."""
    from hermes_cli.goals import _goals_option

    value = _goals_option("max_restart_resumes", DEFAULT_MAX_RESTART_RESUMES, int)
    return value if value > 0 else DEFAULT_MAX_RESTART_RESUMES


def _marker_key(session_id: str) -> str:
    return MARKER_PREFIX + str(session_id)


def _session_db():
    from hermes_cli.goals import _get_session_db

    return _get_session_db()


def _write(db, session_id: str, marker: dict) -> None:
    db.state_meta.set(_marker_key(session_id), json.dumps(marker, ensure_ascii=False))


def _parse(raw: Any) -> Optional[dict]:
    if not raw:
        return None
    try:
        marker = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return marker if isinstance(marker, dict) and marker.get("session_id") else None


def read_marker(session_id: str) -> Optional[dict]:
    """The stored marker for a session, or None when there is none (also for a cleared one)."""
    if not session_id:
        return None
    db = _session_db()
    if db is None:
        return None
    try:
        return _parse(db.state_meta.get(_marker_key(session_id)))
    except PersistenceError as exc:
        logger.debug("goal restart: marker read failed for %s: %s", session_id, exc)
        return None


def note_goal_turn_start(session_id: Any, platform: Any) -> Optional[dict]:
    """Mark a starting goal turn as running; returns the marker, or None when nothing was written.

    No-op without ``goals.resume_on_start``, without a session id, or without an active goal: only a
    turn the goal loop is driving may be resumed as one. An existing marker of this boot is a turn
    this process already owns (a claimed resume), so its ``resumes`` count carries over.
    """
    if not session_id or not resume_on_start_enabled():
        return None
    from hermes_cli.goals import load_goal

    state = load_goal(str(session_id))
    if state is None or state.status != "active":
        return None
    db = _session_db()
    if db is None:
        return None
    previous = read_marker(str(session_id))
    resumes = int((previous or {}).get("resumes") or 0) if (previous or {}).get("boot_id") == _BOOT_ID else 0
    marker = {
        "session_id": str(session_id), "platform": str(platform or ""), "boot_id": _BOOT_ID,
        "started_at": time.time(), "resumes": resumes,
    }
    try:
        _write(db, str(session_id), marker)
    except PersistenceError as exc:
        logger.debug("goal restart: marker write failed for %s: %s", session_id, exc)
        return None
    return marker


def drain_interrupted(result: Any) -> bool:
    """True when the gateway drain cut the turn short: the restart resume still owes it a turn."""
    return isinstance(result, dict) and result.get("turn_exit_reason") == DRAIN_EXIT_REASON


def note_goal_turn_end(session_id: Any, result: Any = None) -> None:
    """Drop the running marker of a finished goal turn. Never raises: a turn must end either way.

    A turn the shutdown drain interrupted (``result``) keeps its marker for the next start.
    """
    if not session_id or not resume_on_start_enabled() or drain_interrupted(result):
        return
    db = _session_db()
    if db is None:
        return
    try:
        db.state_meta.set(_marker_key(str(session_id)), "")
    except PersistenceError as exc:
        logger.debug("goal restart: marker clear failed for %s: %s", session_id, exc)


def _markers(db) -> list[dict]:
    try:
        entries = db.state_meta.list_prefix(MARKER_PREFIX)
    except PersistenceError as exc:
        logger.debug("goal restart: marker scan failed: %s", exc)
        return []
    return [m for m in (_parse(e.value) for e in entries) if m is not None]


async def resume_interrupted_goals(boot: str, runner: Any) -> int:
    """Give every goal turn a restart cut off exactly one continuation. Returns how many it queued.

    Run once per gateway start, after the adapters are published (so the continuation has a route).
    ``boot`` is this process's :func:`boot_id`; a marker carrying it is a live turn and is skipped.
    """
    if not resume_on_start_enabled():
        return 0
    db = _session_db()
    if db is None:
        return 0
    from hermes_cli.goals import GoalManager

    limit = max_restart_resumes()
    resumed = 0
    for marker in _markers(db):
        session_id = str(marker.get("session_id"))
        if marker.get("boot_id") == boot:
            continue  # a turn of this very process, not a casualty of the restart
        mgr = GoalManager(session_id=session_id)
        if not mgr.is_active():
            # The goal was finished, paused or cleared before the restart: nothing to continue.
            note_goal_turn_end(session_id)
            continue
        await _settle_cut_turn(runner, session_id)
        if session_owned(runner, session_id):
            # A running turn or a committed admission already owns this session's next turn; a
            # second one would double the continuation.
            note_goal_turn_end(session_id)
            continue
        resumes = int(marker.get("resumes") or 0)
        if resumes >= limit:
            logger.warning(
                "goal restart: session %s hit %d restart resume(s) — pausing the goal",
                session_id, resumes)
            with contextlib.suppress(RuntimeError):  # replaced meanwhile: the new goal is not at the limit
                mgr.pause(reason=RESTART_LIMIT_REASON)
            note_goal_turn_end(session_id)
            continue
        prompt = mgr.next_continuation_prompt()
        if not prompt:
            note_goal_turn_end(session_id)
            continue
        # Claim before acting: one atomic write rebinds the marker to this boot with the raised
        # count, so a second scan sees a live turn of this process and queues nothing, and the
        # resumed turn's own note_goal_turn_start carries the count forward.
        platform = str(marker.get("platform") or "")
        try:
            _write(db, session_id, {
                "session_id": session_id, "platform": platform, "boot_id": boot,
                "started_at": time.time(), "resumes": resumes + 1,
            })
        except PersistenceError as exc:
            logger.debug("goal restart: claim failed for %s: %s", session_id, exc)
            continue
        if await _queue(runner, session_id, platform, prompt):
            resumed += 1
        else:
            # Nothing could carry the continuation (no adapter, no routable session): drop the claim
            # instead of leaving a marker that every later start would try again.
            note_goal_turn_end(session_id)
    if resumed:
        logger.info("goal restart: resumed %d restart-interrupted goal turn(s)", resumed)
    return resumed


def session_owned(runner: Any, session_id: str) -> bool:
    """True when a running turn slot or a committed admission already owns the session's next turn.

    Same ownership test as the startup auto-resume: skip a session that holds an admission, and one
    whose slot is running or claimed (``_AGENT_PENDING_SENTINEL``). The restart flag on the
    session entry is not read.
    """
    try:
        entry = runner.session_store.lookup_by_session_id(str(session_id))
        if entry is None:
            return False
        from gateway.session_authorities import all_authorities, holds_admission
        if any(holds_admission(authority, entry.session_id, statuses=_LIVE_STATUSES)
               for authority in all_authorities(runner)):
            return True
        return bool(runner._is_session_running(entry.session_key))
    except (AttributeError, OSError, PersistenceError) as exc:
        logger.debug("goal restart: ownership check failed for %s: %s", session_id, exc)
        return True  # unknown: let the existing owner keep it rather than risk a double turn


async def _settle_cut_turn(runner: Any, session_id: str) -> None:
    """Settle the turn the restart cut off (fenced ``unknown`` by boot recovery) as interrupted.

    It goes through the owner's fenced ``resolve_unknown`` (a person's Discard): never replayed. Without
    this the continuation queues behind the ``unknown`` row and the FIFO pauses on ``unknown_execution``.
    """
    try:
        entry = runner.session_store.lookup_by_session_id(str(session_id))
        if entry is None:
            return
        from agent.turn_failure_copy import AUTOMATION_INTERRUPTED_NOTICE
        from gateway.session_authorities import admission_owner, all_authorities
        from gateway.session_contract import SessionRef
        from gateway.session_persistence import authority_persistence
        for authority in all_authorities(runner):
            owner = admission_owner(authority, entry.session_id)
            rows = authority_persistence(authority).admissions.list(session_id=owner)
            if not rows or rows[-1].status != "unknown":
                continue
            row = rows[-1]
            await authority.resolve_unknown_as_owner(
                SessionRef(authority.profile_id, owner), row.admission_id, row.generation,
                notice=AUTOMATION_INTERRUPTED_NOTICE)
            logger.info("goal restart: settled unknown admission %s on %s", row.admission_id, session_id)
            return
    except (AttributeError, OSError, PersistenceError) as exc:
        logger.debug("goal restart: settling the cut turn failed for %s: %s", session_id, exc)


async def _queue(runner: Any, session_id: str, platform: str, prompt: str) -> bool:
    hook = getattr(runner, "_queue_goal_restart_continuation", None)
    if hook is None:
        return False
    try:
        return bool(await hook(session_id, platform, prompt))
    except (OSError, RuntimeError, PersistenceError) as exc:
        logger.debug("goal restart: continuation failed for %s: %s", session_id, exc)
        return False


__all__ = [
    "MARKER_PREFIX",
    "RESTART_LIMIT_REASON",
    "boot_id",
    "drain_interrupted",
    "max_restart_resumes",
    "note_goal_turn_end",
    "note_goal_turn_start",
    "read_marker",
    "resume_interrupted_goals",
    "resume_on_start_enabled",
    "session_owned",
]
