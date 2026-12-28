"""A batch answer already locked with ``clarify.lock`` survives a cancel-all closing frame (Ink Esc / Desktop
Skip: ``{cancelled: true}``, no ``answers``): the wait keeps the locked answer and reports ``cancelled``, never
``submitted``. Driven through the real dispatcher against a real ``ask_clarify_batch`` wait."""
import asyncio
import threading
from types import SimpleNamespace

import pytest

from gateway.config import Platform

QUESTIONS = [{'qid': 'q0', 'question': 'colour?', 'choices': ['red', 'blue'], 'multi_select': False},
             {'qid': 'q1', 'question': 'size?', 'choices': None, 'multi_select': False}]


class _Peer:
    def __init__(self):
        self.frames = []

    def write(self, frame):
        self.frames.append(frame)
        return True

    def close(self):
        pass


async def _wait_for(predicate, timeout=5.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        assert loop.time() < deadline
        await asyncio.sleep(0.01)


async def _authority(tmp_path, monkeypatch, answer):
    from gateway.config import GatewayConfig
    from gateway.session import SessionSource, SessionStore
    from gateway.session_authority import LiveSession, initialize_session_authority
    from persistence.conversation.sessions import NewSession
    from persistence.core.identity import SessionId

    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    store = SessionStore(tmp_path / 'sessions', GatewayConfig())
    runner = SimpleNamespace(_session_db=store.persistence, session_store=store, _draining=False,
                             _handle_message=answer, _adapter_for_source=lambda source: None)
    authority = await initialize_session_authority(runner, profile_id='p', instance_id='owner')
    authority.persistence.sessions.create(NewSession(session_id=SessionId('s'), source='telegram'))
    authority.sessions['s'] = LiveSession(SessionSource(platform=Platform.TELEGRAM, chat_id='c'), 's')
    return authority


def _start_batch(authority):
    from gateway.session_clarify_batch import ask_clarify_batch
    peer = _Peer()
    authority.sessions['s'].event_stream.fanout.attach(peer)
    turn = SimpleNamespace(_approval_owner=(authority, 's', 1), _ctx=SimpleNamespace(
        source=SimpleNamespace(platform=Platform.LOCAL), agent_holder=[SimpleNamespace(_interrupt_requested=False)]))
    out = {}
    worker = threading.Thread(target=lambda: out.update(ask_clarify_batch(turn, QUESTIONS)), daemon=True)
    worker.start()
    return peer, worker, out


@pytest.mark.asyncio
async def test_a_cancel_marker_after_a_lock_keeps_the_answer_and_reports_cancelled(tmp_path, monkeypatch):
    from gateway.session_controls import AuthorityConnection

    async def answer(event):
        return 'ok'
    authority = await _authority(tmp_path, monkeypatch, answer)
    connection = AuthorityConnection(authority, object(), {'user_id': 'owner'})
    try:
        await connection.dispatch({'id': 1, 'method': 'session.resume', 'params': {'session_id': 's'}})
        peer, worker, out = _start_batch(authority)
        await _wait_for(lambda: any(f.get('method') == 'clarify' for f in peer.frames))
        rid = next(f['id'] for f in peer.frames if f.get('method') == 'clarify')
        locked = await connection.dispatch({'id': 2, 'method': 'clarify.lock', 'params': {
            'request_id': rid, 'question_id': 'q0', 'answer': 'blue'}})
        assert locked['result'] == {'status': 'ok', 'remaining': ['q1']}
        connection._resolve_response({'jsonrpc': '2.0', 'id': rid, 'result': {'cancelled': True}})
        await asyncio.to_thread(worker.join, 10)
        assert not worker.is_alive()
    finally:
        await connection.close()
    assert out == {'answers': {'q0': 'blue'}, 'outcome': 'cancelled'}, out
