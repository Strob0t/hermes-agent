"""A clarify batch asked while no desktop viewer is attached waits for the reconnect (replay) instead of
ending ``timed_out`` at once; a batch no viewer ever got ends ``undelivered`` with a notice."""
import threading
import time
from types import SimpleNamespace

from gateway.config import Platform

QUESTIONS = [{'qid': 'q0', 'question': 'colour?', 'choices': ['red', 'blue'], 'multi_select': False}]


class _Peer:
    def __init__(self):
        self.frames = []

    def write(self, obj: dict) -> bool:
        self.frames.append(obj)
        return True

    def close(self) -> None:
        pass


def _turn(attached):
    from gateway.session_events import SessionEvents
    events, peer = SessionEvents(), _Peer()
    if attached:
        events.fanout.attach(peer)
    agent = SimpleNamespace(_interrupt_requested=False)
    authority = SimpleNamespace(sessions={'s1': SimpleNamespace(event_stream=events)})
    turn = SimpleNamespace(_approval_owner=(authority, 's1', 1), _ctx=SimpleNamespace(
        source=SimpleNamespace(platform=Platform.LOCAL), agent_holder=[agent]))
    return turn, events, peer, agent


def _run(turn, monkeypatch, timeout):
    monkeypatch.setattr('approval.clarify_gateway.get_clarify_timeout', lambda: timeout)
    from gateway.session_clarify_batch import ask_clarify_batch
    out = {}
    worker = threading.Thread(target=lambda: out.update(ask_clarify_batch(turn, QUESTIONS)), daemon=True)
    worker.start()
    return worker, out


def _wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_no_viewer_then_reconnect_gets_the_question_and_answers(monkeypatch):
    from gateway.session_server_requests import open_requests, resolve
    turn, events, peer, _agent = _turn(attached=False)
    worker, out = _run(turn, monkeypatch, 0)
    time.sleep(0.2)
    assert worker.is_alive()
    events.fanout.attach(peer)
    _wait_for(lambda: open_requests(events, 's1'))
    [request] = open_requests(events, 's1')
    assert request['method'] == 'clarify' and request['params']['questions'][0]['qid'] == 'q0'
    assert resolve({'jsonrpc': '2.0', 'id': request['id'],
                    'result': {'answers': {'q0': 'blue'}, 'outcome': 'submitted'}})
    worker.join(5)
    assert out == {'answers': {'q0': 'blue'}, 'outcome': 'submitted'}
    assert open_requests(events, 's1') == []


def test_no_viewer_interrupt_is_cancelled(monkeypatch):
    from gateway.session_server_requests import open_requests
    turn, events, _peer, agent = _turn(attached=False)
    worker, out = _run(turn, monkeypatch, 0)
    _wait_for(lambda: open_requests(events, 's1'))
    agent._interrupt_requested = True
    worker.join(5)
    assert out == {'answers': {}, 'outcome': 'cancelled'}
    assert open_requests(events, 's1') == []


def test_no_viewer_timeout_is_undelivered_with_notice(monkeypatch):
    from gateway.session_server_requests import open_requests
    turn, events, _peer, _agent = _turn(attached=False)
    started = time.monotonic()
    worker, out = _run(turn, monkeypatch, 1)
    worker.join(5)
    assert time.monotonic() - started >= 0.9
    assert out == {'answers': {}, 'outcome': 'undelivered', 'notice': 'no desktop viewer attached'}
    assert open_requests(events, 's1') == []


def test_viewer_attached_from_the_start_is_unchanged(monkeypatch):
    from gateway.session_server_requests import resolve
    turn, _events, peer, _agent = _turn(attached=True)
    worker, out = _run(turn, monkeypatch, 0)
    _wait_for(lambda: any(f.get('method') == 'clarify' for f in peer.frames))
    [request] = [f for f in peer.frames if f.get('method') == 'clarify']
    assert resolve({'jsonrpc': '2.0', 'id': request['id'],
                    'result': {'answers': {'q0': 'red'}, 'outcome': 'submitted'}})
    worker.join(5)
    assert out == {'answers': {'q0': 'red'}, 'outcome': 'submitted'}


def test_viewer_attached_from_the_start_timeout_stays_timed_out(monkeypatch):
    turn, _events, peer, _agent = _turn(attached=True)
    worker, out = _run(turn, monkeypatch, 1)
    worker.join(5)
    assert any(f.get('method') == 'clarify' for f in peer.frames)
    assert out == {'answers': {}, 'outcome': 'timed_out'}
