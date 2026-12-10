"""A transient storage read error in settlement recovery does not lose the reply (finding 1282cca4ed93)."""
import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from gateway import session_results
from gateway import session_settlement_recovery as recovery
from gateway.session_authority import LiveSession, SessionAuthority
from gateway.session_contract import SessionActor, SessionRef, Submission
from persistence.conversation.sessions import NewSession
from persistence_assembly import open_persistence, profile_scope

# Copied from tests/gateway/test_session_authority_cancel_settlement.py: the image does not ship the tests package.
ACTOR = SessionActor('human', 'owned', frozenset({'session:submit', 'session:control'}), 'cli')
REF = SessionRef('owned', 's')

_HANDLES = []


# Copied from tests/gateway/fixtures/storage_handles.py: the image does not ship the tests package.
def storage_handle(home):
    _HANDLES.append(open_persistence(profile_scope(home=home)))
    return _HANDLES[-1]


# Copied from tests/fixtures/storage_seed.py (only the arguments used): the image does not ship the tests package.
def seed_session(store, session_id, source):
    store.sessions.create(NewSession(session_id=session_id, source=source))
    return session_id


# Copied from tests/gateway/test_session_authority_cancel_settlement.py: the image does not ship the tests package.
def _authority(tmp_path, monkeypatch, platform=None):
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    persistence = storage_handle(tmp_path)
    seed_session(persistence, 's', 'test')
    epoch = persistence.runtime.begin_epoch(instance_id='current')
    runner = SimpleNamespace(_draining=False, config=SimpleNamespace(multiplex_profiles=False),
                             _adapter_for_source=lambda source: None)
    authority = SessionAuthority(runner, profile_id='owned', instance_id='current', epoch=epoch,
                                 persistence=persistence)
    authority.sessions['s'] = LiveSession(SimpleNamespace(platform=platform, user_id='human'), 'route')
    return storage_handle(tmp_path), authority


@pytest.mark.asyncio
async def test_recovered_reply_survives_transient_result_read_failure(tmp_path, monkeypatch):
    db, authority = _authority(tmp_path, monkeypatch)
    monkeypatch.setattr(authority, '_schedule', lambda ref: None)
    monkeypatch.setattr(recovery, '_SETTLE_RETRY_DELAYS_S', ())
    monkeypatch.setattr(recovery, '_RECOVERY_READ_RETRY_DELAY_S', 0.01)

    async def execute(owner, ref, row):
        owner.pending_results[row['admission_id']] = {
            'result': {'final_response': 'committed answer', 'completed': True}, 'usage': {}}
        return 'committed answer'

    monkeypatch.setattr('gateway.session_finite.execute_finite_admission', execute)
    finish = session_results.finish_result

    def commit_then_error(*args, **kwargs):
        finish(*args, **kwargs)
        raise OSError('settlement acknowledgement lost')

    monkeypatch.setattr(session_results, 'finish_result', commit_then_error)
    read = session_results.admission_result
    reads = 0

    def read_after_transient_lock(*args, **kwargs):
        nonlocal reads
        reads += 1
        if reads == 1:
            raise sqlite3.OperationalError('database is locked')
        return read(*args, **kwargs)

    monkeypatch.setattr(session_results, 'admission_result', read_after_transient_lock)
    with db:
        receipt = await authority.submit(ACTOR, Submission('committed', REF, {'text': 'work'}, 'queue'))
        authority.native_waiters.add(receipt.admission_id)
        waiter = authority.waiters[receipt.admission_id] = asyncio.get_running_loop().create_future()
        await asyncio.wait_for(authority._drain(REF), 5)
        assert await asyncio.wait_for(waiter, 1) == 'committed answer'
        assert reads == 2
        assert receipt.admission_id not in authority.pending_results


@pytest.mark.asyncio
async def test_read_retry_is_bounded_and_stops_with_the_authority(monkeypatch):
    monkeypatch.setattr(recovery, '_RECOVERY_READ_RETRY_DELAY_S', 0)
    calls = []

    def always_locked():
        calls.append(1)
        raise sqlite3.OperationalError('database is locked')

    with pytest.raises(sqlite3.OperationalError):
        await recovery.read_with_retry(type('A', (), {})(), always_locked)
    assert len(calls) == recovery._RECOVERY_READ_TRIES

    calls.clear()
    with pytest.raises(sqlite3.OperationalError):
        await recovery.read_with_retry(type('A', (), {'_stopping': True})(), always_locked)
    assert len(calls) == 1
