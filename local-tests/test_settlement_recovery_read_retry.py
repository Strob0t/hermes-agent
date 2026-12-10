"""A transient storage read error in settlement recovery does not lose the reply (finding 1282cca4ed93)."""
import asyncio
import sqlite3

import pytest

from gateway import session_results
from gateway import session_settlement_recovery as recovery
from gateway.session_contract import Submission
from tests.gateway.test_session_authority_cancel_settlement import _authority, ACTOR, REF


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
