"""Clarify questions a producer turn asks while no viewer can answer: parked in state.db, not declined.

A producer turn (``local_automation_v1``: Bot Chat DM, plugin or heartbeat injection, a ``/loop`` wake) has
no one to ask when no viewer holding ``session:respond`` is attached. Instead of a decline, its questions
become one ``parked_clarify`` row and one replayable ``clarify`` batch request with no waiting thread
(``session_server_requests.park``). The tool answers ``parked`` at once and the turn goes on. The next
viewer gets the request in ``open_requests``; its answer or skip is admitted as a ``clarify-answer``
producer turn in the same session, under the request id, so a second settle (two windows, a restart
between the row write and the admission) admits nothing new. The row survives a restart: the in-memory
request is re-opened under its own id before each ``open_requests`` read (:func:`rehydrate_parked`).
Expiry (``agent.clarify_park_ttl``) is lazy: each park, rehydrate and boot expires the due rows.
"""
from __future__ import annotations

import asyncio
import logging
import time

from gateway.session_clarify_batch import _QUESTION_KEYS

logger = logging.getLogger(__name__)

PRODUCER = 'clarify-answer'
PARK_NOTICE = ("No one can answer now: nobody has this chat open. The question is parked. It shows to the user "
               "when they open this chat, and their answer arrives later as a new user message in this session. "
               "Do not wait for it. Continue with a safe default or end this turn.")
DEFAULT_TTL_S = 86400

_tasks: set = set()


def park_ttl() -> int:
    """``agent.clarify_park_ttl`` seconds, the default when unset or not a number."""
    from hermes_cli.config import load_config
    raw = ((load_config() or {}).get('agent') or {}).get('clarify_park_ttl', DEFAULT_TTL_S)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TTL_S


def _store(authority):
    from gateway.session_persistence import authority_persistence
    return authority_persistence(authority).parked_clarify


def park_clarify(turn, questions) -> dict:
    """Park the clarify tool's whole batch for the next viewer; the reply the tool returns at once."""
    from gateway import session_server_requests
    authority, session_id, _generation = turn._approval_owner
    live = authority.sessions[session_id]
    asked_at = time.time()
    wire = [{key: entry.get(key) for key in _QUESTION_KEYS if entry.get(key) is not None} for entry in questions]
    params = {'questions': wire, 'parked': True, 'asked_at': asked_at}
    qids = tuple(entry['qid'] for entry in questions)
    expire_due(authority, now=asked_at)
    request_id = session_server_requests.park(live.event_stream, session_id, 'clarify', params, qids=qids,
                                              on_settle=_on_settle(authority))
    _store(authority).park(request_id=request_id, session_id=session_id, params=params, qids=qids,
                           asked_at=asked_at, expires_at=asked_at + park_ttl())
    return {'answers': {}, 'outcome': 'parked', 'notice': PARK_NOTICE}


def rehydrate_parked(authority, session_id) -> None:
    """Re-open *session_id*'s open rows as requests on its live stream (after a restart or a remount)."""
    from gateway import session_server_requests
    live = authority.sessions.get(session_id)
    if live is None:
        return
    expire_due(authority)
    for row in _store(authority).list_open(session_id):
        params = {key: value for key, value in row.params.items() if key != 'session_id'}
        session_server_requests.park(live.event_stream, session_id, 'clarify', params, qids=row.qids,
                                     on_settle=_on_settle(authority), request_id=row.request_id)


def expire_due(authority, *, now=None) -> int:
    """Expire the rows past their TTL; their open requests are withdrawn (``request.cancel`` timeout)."""
    from gateway import session_server_requests
    expired = _store(authority).expire(before=time.time() if now is None else now)
    for row in expired:
        if not session_server_requests.drop_parked(row.request_id) and (live := authority.sessions.get(row.session_id)):
            live.event_stream.publish(row.session_id, {'id': row.request_id, 'method': 'clarify', 'reason': 'timeout'},
                                      event_type='request.cancel')
    return len(expired)


def forget_parked(authority, session_id) -> None:
    """A deleted or reset session's parked questions expire; their requests are withdrawn."""
    from gateway import session_server_requests
    store = _store(authority)
    for row in store.list_open(session_id):
        session_server_requests.drop_parked(row.request_id)
    store.expire_session(session_id, settled_at=time.time())


def _on_settle(authority):
    def settled(request_id, result):
        row = _store(authority).get(request_id)
        if row is None:
            return
        coro = deliver_answer(authority, row, result)
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            task = asyncio.run_coroutine_threadsafe(coro, authority._loop)
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return settled


def _answer_text(row, result) -> tuple[str, str]:
    """``(status, text)`` of a settle: the answers as Q/A lines, or the skip line."""
    answers = (result or {}).get('answers') or {}
    questions = {q['qid']: q['question'] for q in row.params.get('questions') or ()}
    given = {qid: answer for qid in row.qids if isinstance(answer := answers.get(qid), str) and answer.strip()}
    if (result or {}).get('outcome') == 'cancelled' or not given:
        asked = '; '.join(questions.get(qid, '') for qid in row.qids)
        return 'skipped', f'[The user skipped your parked question: {asked}]'
    lines = ['[Answer to your parked question]']
    for qid in row.qids:
        lines.append(f'Q: {questions.get(qid, "")}\nA: {given.get(qid, "(skipped)")}')
    return 'answered', '\n'.join(lines)


async def deliver_answer(authority, row, result) -> bool:
    """Settle *row* and admit its answer (or skip) as a producer turn in its session, once per request id."""
    from gateway.config import Platform
    from gateway.session_authorities import owner_scope
    from gateway.session_automation import admit_route_wake
    from gateway.session_local_recovery import local_adapter_map, restore_local_session
    status, text = _answer_text(row, result)
    store = _store(authority)
    await asyncio.to_thread(store.settle, row.request_id, status, settled_at=time.time())
    current = await asyncio.to_thread(store.get, row.request_id)
    if current is None or current.status == 'expired':
        return False
    with owner_scope(authority):
        if authority.sessions.get(row.session_id) is None:
            restore_local_session(authority, row.session_id)
        source = authority.sessions[row.session_id].source
        return await admit_route_wake(authority.runner, local_adapter_map(authority)[Platform.LOCAL], source, text,
                                      PRODUCER, request_id=row.request_id)
