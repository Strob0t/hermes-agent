"""A replayed clarify batch ends only on answers or an explicit ``{"cancelled": true}``: an empty or error
frame from a viewer (a replayed card it could not render) leaves the batch open for the next viewer. A batch
never replayed still cancels on ``{}`` (clients without the marker)."""
import logging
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


def _start(monkeypatch, timeout=0, replay=True):
    from gateway.session_clarify_batch import ask_clarify_batch
    from gateway.session_events import SessionEvents
    monkeypatch.setattr('approval.clarify_gateway.get_clarify_timeout', lambda: timeout)
    events, peer = SessionEvents(), _Peer()
    events.fanout.attach(peer)
    authority = SimpleNamespace(sessions={'s1': SimpleNamespace(event_stream=events)})
    turn = SimpleNamespace(_approval_owner=(authority, 's1', 1), _ctx=SimpleNamespace(
        source=SimpleNamespace(platform=Platform.LOCAL), agent_holder=[SimpleNamespace(_interrupt_requested=False)]))
    out = {}
    worker = threading.Thread(target=lambda: out.update(ask_clarify_batch(turn, QUESTIONS)), daemon=True)
    worker.start()
    _wait_for((lambda: _open(events)) if replay else (lambda: any(f.get('method') == 'clarify' for f in peer.frames)))
    return worker, out, events, peer


def _open(events):
    from gateway.session_server_requests import open_requests
    return open_requests(events, 's1')


def _wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _frame(request_id, **body):
    return {'jsonrpc': '2.0', 'id': request_id, **body}


def test_replayed_empty_frame_keeps_batch_open_then_answer_submits(monkeypatch, caplog):
    from gateway.session_server_requests import resolve
    caplog.set_level(logging.INFO, logger='gateway.session_server_requests')
    worker, out, events, _peer = _start(monkeypatch)
    [request] = _open(events)
    assert resolve(_frame(request['id'], result={}))
    time.sleep(0.4)
    assert worker.is_alive() and [r['id'] for r in _open(events)] == [request['id']]
    assert f"server request {request['id']} (clarify): frame=empty replayed=True settled=False" in caplog.text
    assert resolve(_frame(request['id'], result={'answers': {'q0': 'blue'}}))
    worker.join(5)
    assert out == {'answers': {'q0': 'blue'}, 'outcome': 'submitted'}
    assert f"server request {request['id']} (clarify): frame=answers replayed=True settled=True" in caplog.text


def test_error_frame_keeps_batch_open_until_timeout(monkeypatch, caplog):
    from gateway.session_server_requests import resolve
    caplog.set_level(logging.INFO, logger='gateway.session_server_requests')
    worker, out, events, _peer = _start(monkeypatch, timeout=1)
    [request] = _open(events)
    assert resolve(_frame(request['id'], error={'code': -32603, 'message': 'internal'}))
    assert "frame=error -32603" in caplog.text and "settled=False" in caplog.text
    assert worker.is_alive() and _open(events)
    worker.join(5)
    assert not worker.is_alive()
    assert out['outcome'] == 'timed_out' and out['answers'] == {}
    assert _open(events) == []


def test_cancel_marker_cancels(monkeypatch):
    from gateway.session_server_requests import resolve
    worker, out, events, _peer = _start(monkeypatch)
    [request] = _open(events)
    assert resolve(_frame(request['id'], result={'cancelled': True}))
    worker.join(5)
    assert out['outcome'] == 'cancelled' and out['answers'] == {}
    assert _open(events) == []


def test_normal_answer_submits(monkeypatch):
    from gateway.session_server_requests import resolve
    worker, out, events, _peer = _start(monkeypatch)
    [request] = _open(events)
    assert resolve(_frame(request['id'], result={'answers': {'q0': 'red'}, 'outcome': 'submitted'}))
    worker.join(5)
    assert out == {'answers': {'q0': 'red'}, 'outcome': 'submitted'}


def test_not_replayed_empty_frame_cancels(monkeypatch, caplog):
    from gateway.session_server_requests import resolve
    caplog.set_level(logging.INFO, logger='gateway.session_server_requests')
    worker, out, events, peer = _start(monkeypatch, replay=False)
    rid = next(f['id'] for f in peer.frames if f.get('method') == 'clarify')
    assert resolve(_frame(rid, result={}))
    worker.join(5)
    assert out['outcome'] == 'cancelled' and out['answers'] == {}
    assert f"server request {rid} (clarify): frame=empty replayed=False settled=True" in caplog.text
    assert _open(events) == []
