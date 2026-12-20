"""A clarify question no viewer can answer is parked in state.db instead of declined.

A producer turn (``local_automation_v1``) with no viewer holding ``session:respond`` parks its questions
as one ``clarify`` batch request: the tool returns ``parked`` at once, the request replays to the next
viewer, and its answer (or skip) is admitted as a ``clarify-answer`` producer turn in the same session.
Real gateway runtime, authority, local adapter and SQLite; only the model call is stubbed: it runs the
real clarify tool through the turn's real ``TurnRunner`` callback.
"""
import asyncio
import inspect
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
import pytest_asyncio

from agent import secret_scope
from gateway.run import GatewayRunner


# Copied from tests/waiting.py: the image does not ship the tests package.
def _timed_out(what, timeout):
    return AssertionError(f"timed out after {timeout}s waiting for {what or 'the condition'}")


async def async_wait_until(predicate, timeout=10.0, interval=0.01, what=None):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if inspect.isawaitable(value):
            value = await value
        if value:
            return value
        if time.monotonic() >= deadline:
            raise _timed_out(what, timeout)
        await asyncio.sleep(interval)


ASK = 'ASK '
PRODUCER = 'park-test'


class _Gateway:
    def __init__(self, tmp_path, monkeypatch):
        from pathlib import Path
        self.tmp_path, self.home = tmp_path, tmp_path / '.hermes'
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.home / 'config.yaml').write_text(json.dumps({
            'model': {'default': 'm', 'provider': 'custom', 'base_url': 'http://127.0.0.1:9/v1', 'api_key': 'x'},
            'agent': {'clarify_timeout': 90}}))
        monkeypatch.setattr(Path, 'home', lambda: tmp_path)
        monkeypatch.setenv('HERMES_HOME', str(self.home))
        self.turns, self.results, self.connections, self.runner = [], [], [], None
        self.policy_override = None
        gateway = self

        async def model(runner, message, context_prompt, history, source, session_id, **_kwargs):
            gateway.turns.append(SimpleNamespace(chat=source.chat_id, text=message, sid=session_id))
            if message.startswith(ASK):
                with runner._profile_scope_for_source(source):
                    gateway.results.append(await gateway._clarify(runner, source, session_id, message[len(ASK):]))
            turn = [{'role': 'user', 'content': message}, {'role': 'assistant', 'content': 'ack'}]
            return {'final_response': 'ack', 'messages': [*history, *turn], 'api_calls': 1, 'tools': [], 'agent_persisted': False,
                    'history_offset': len(history), 'session_id': session_id}

        monkeypatch.setattr(GatewayRunner, '_run_agent', model)

    async def _clarify(self, runner, source, session_id, question):
        from gateway.run_turn_runner import TurnRunner
        from gateway.session_local_recovery import local_adapter
        from gateway.turn_context import TurnContext
        from tools.clarify_tool import clarify_tool
        authority = self.authority
        adapter = local_adapter(authority)
        saved = adapter.policies.get(source.chat_id)
        if self.policy_override is not None:
            adapter.policies[source.chat_id] = self.policy_override(saved)
        ctx = TurnContext(source=source, session_id=session_id, session_key=authority.sessions[source.chat_id].route)
        ctx._loop_for_step = asyncio.get_running_loop()
        ctx._status_adapter = adapter
        ctx._status_chat_id = source.chat_id
        turn = TurnRunner(runner, ctx)
        started = time.monotonic()
        try:
            raw = await asyncio.to_thread(clarify_tool, [{'question': question, 'choices': ['red', 'blue']}],
                                          turn._clarify_callback_sync)
        finally:
            adapter.policies[source.chat_id] = saved
        return SimpleNamespace(result=json.loads(raw), elapsed=time.monotonic() - started)

    async def start(self):
        from gateway.config import GatewayConfig
        from gateway.run_runtime import initialize_gateway_runtime
        from gateway.runtime_ownership import process_ownership
        config = GatewayConfig()
        config.multiplex_profiles = True
        config._runtime_profile_homes = (('default', self.home),)  # ty: ignore[missing-attribute] -- set at runtime
        self.runner = GatewayRunner(config)
        process_ownership.reserve([self.home])
        await initialize_gateway_runtime(self.runner)
        self.authority = self.runner.session_authorities.for_home(self.home)  # ty: ignore[missing-attribute] -- set by initialize_gateway_runtime

    async def stop(self):
        from gateway.runtime_ownership import process_ownership
        from persistence_assembly import close_stores_under
        for connection in self.connections:
            await connection.close()
        self.connections = []
        for authority in getattr(self.runner, 'session_authorities', None) or []:
            close_stores_under(authority.persistence.scope.profile_dir)
        process_ownership.release(self.home)

    def connect(self):
        from gateway.session_controls import AuthorityConnection
        connection = AuthorityConnection(self.authority, object(), {'user_id': 'uid:1000'})
        self.connections.append(connection)
        return connection

    def create(self, request_id='chat'):
        from gateway.session_authorities import owner_scope
        from gateway.session_local import create_local_session
        with owner_scope(self.authority):
            return create_local_session(self.authority, self.connect().actor, dict(
                request_id=request_id, source='cli', cwd=str(self.tmp_path), toolsets=[])).session_id

    async def watch(self, sid):
        viewer = self.connect()
        reply = await viewer.dispatch({'id': 'watch', 'method': 'session.resume', 'params': {'session_id': sid}})
        assert 'result' in reply, reply
        return viewer, reply['result']

    async def unwatch(self, viewer, sid):
        await viewer.dispatch({'id': 'detach', 'method': 'session.detach', 'params': {
            'session_id': sid, 'subscription_id': viewer.subscriptions[sid]}})

    async def produce(self, sid, question, request_id):
        from gateway.session_authorities import owner_scope
        from gateway.session_automation import admit_route_wake
        from gateway.session_local_recovery import local_adapter
        live = self.authority.sessions[sid]
        with owner_scope(self.authority):
            assert await admit_route_wake(self.runner, local_adapter(self.authority), live.source, ASK + question,
                                          PRODUCER, request_id=request_id)

    def rows(self, sid):
        return self.authority.persistence.admissions.list(session_id=sid, pending_only=False)

    def answers(self, sid):
        return [row for row in self.rows(sid) if 'clarify-answer' in row.request_id]

    async def settled(self, sid, count):
        def done():
            rows = self.rows(sid)
            return len(rows) >= count and all(row.status == 'terminal' for row in rows)
        await async_wait_until(done, timeout=30, what=f'{count} settled admissions')

    def parked(self, sid):
        return self.authority.persistence.parked_clarify.list_open(sid)

    def transcript(self, sid):
        return [(row.role, row.content) for row in self.authority.persistence.messages.read_transcript(sid)]


@pytest_asyncio.fixture
async def gateway(tmp_path, monkeypatch):
    gateway = _Gateway(tmp_path, monkeypatch)
    await gateway.start()
    try:
        yield gateway
    finally:
        await gateway.stop()
        # Process-global latch; local-tests has no conftest reset.
        secret_scope.set_multiplex_active(False)


async def _park(gateway, question='Pick a colour', request_id='p1'):
    """A producer turn with no viewer attached asks *question*; returns (sid, its clarify result)."""
    sid = getattr(gateway, 'sid', None) or gateway.create()
    gateway.sid = sid
    before = len(gateway.results)
    await gateway.produce(sid, question, request_id)
    await gateway.settled(sid, len(gateway.rows(sid)))
    assert len(gateway.results) == before + 1
    return sid, gateway.results[-1]


def _answer(request, qid_value):
    return {'jsonrpc': '2.0', 'id': request['id'], 'result': {'answers': {
        q['qid']: qid_value for q in request['params']['questions']}}}


@pytest.mark.asyncio
async def test_producer_turn_without_viewer_parks(gateway):
    from gateway.session_clarify_park import PARK_NOTICE
    sid, asked = await _park(gateway)
    assert asked.result['outcome'] == 'parked'
    assert asked.result['notice'] == PARK_NOTICE
    assert [r['status'] for r in asked.result['responses']] == ['unanswered']
    [row] = gateway.parked(sid)
    assert row.status == 'open' and row.params['questions'][0]['question'] == 'Pick a colour'
    assert row.expires_at - row.asked_at == 86400  # agent.clarify_park_ttl default


@pytest.mark.asyncio
async def test_parked_turn_ends_without_wait(gateway, monkeypatch):
    from gateway import session_server_requests
    waited = []
    real = session_server_requests._ask
    monkeypatch.setattr(session_server_requests, '_ask', lambda *a, **k: (waited.append(a), real(*a, **k))[1])
    sid, asked = await _park(gateway)
    assert asked.result['outcome'] == 'parked' and asked.elapsed < 1
    assert waited == []
    assert all(row.status == 'terminal' for row in gateway.rows(sid))


@pytest.mark.asyncio
async def test_parked_request_replays_on_attach(gateway):
    sid, _asked = await _park(gateway)
    [row] = gateway.parked(sid)
    _viewer, resumed = await gateway.watch(sid)
    [request] = resumed['open_requests']
    assert (request['id'], request['method']) == (row.request_id, 'clarify')
    assert request['params']['parked'] is True
    assert [q['question'] for q in request['params']['questions']] == ['Pick a colour']


@pytest.mark.asyncio
async def test_parked_answer_lands_as_user_message_same_session(gateway):
    sid, _asked = await _park(gateway)
    viewer, resumed = await gateway.watch(sid)
    [request] = resumed['open_requests']
    count = len(gateway.rows(sid))
    await viewer.dispatch(_answer(request, 'blue'))
    await gateway.settled(sid, count + 1)
    [admission] = gateway.answers(sid)
    assert request['id'] in admission.request_id
    assert gateway.turns[-1].chat == sid and 'Q: Pick a colour' in gateway.turns[-1].text
    assert 'A: blue' in gateway.turns[-1].text
    rows = gateway.transcript(sid)
    at = max(i for i, (role, content) in enumerate(rows) if role == 'user' and 'A: blue' in (content or ''))
    assert any(role == 'assistant' for role, _ in rows[at + 1:])
    assert gateway.parked(sid) == ()


@pytest.mark.asyncio
async def test_parked_skip_admits_skip_message(gateway):
    sid, _asked = await _park(gateway)
    viewer, resumed = await gateway.watch(sid)
    [request] = resumed['open_requests']
    count = len(gateway.rows(sid))
    await viewer.dispatch({'jsonrpc': '2.0', 'id': request['id'], 'result': {'cancelled': True}})
    await gateway.settled(sid, count + 1)
    assert len(gateway.answers(sid)) == 1
    assert gateway.turns[-1].text.startswith('[The user skipped your parked question: Pick a colour]')
    assert gateway.authority.persistence.parked_clarify.get(request['id']).status == 'skipped'


@pytest.mark.asyncio
async def test_parked_request_expires(gateway):
    from gateway.session_clarify_park import expire_due
    sid, _asked = await _park(gateway)
    [row] = gateway.parked(sid)
    stream = gateway.authority.sessions[sid].event_stream
    count = len(gateway.rows(sid))
    assert expire_due(gateway.authority, now=row.expires_at + 1) == 1
    assert gateway.authority.persistence.parked_clarify.get(row.request_id).status == 'expired'
    cancels = [frame for frame in stream.since(stream.epoch, 0)['events'] if frame.get('type') == 'request.cancel']
    assert any(frame['payload'] == {'id': row.request_id, 'method': 'clarify', 'reason': 'timeout'} for frame in cancels)
    _viewer, resumed = await gateway.watch(sid)
    assert resumed['open_requests'] == []
    assert len(gateway.rows(sid)) == count


@pytest.mark.asyncio
async def test_second_parked_question_same_session(gateway):
    sid, _first = await _park(gateway, 'First?', 'p1')
    await _park(gateway, 'Second?', 'p2')
    viewer, resumed = await gateway.watch(sid)
    assert [r['params']['questions'][0]['question'] for r in resumed['open_requests']] == ['First?', 'Second?']
    count = len(gateway.rows(sid))
    for request, value in zip(resumed['open_requests'], ('red', 'blue')):
        await viewer.dispatch(_answer(request, value))
        count += 1
        await gateway.settled(sid, count)
    texts = [turn.text for turn in gateway.turns if turn.text.startswith('[Answer to your parked question]')]
    assert len(texts) == 2 and 'Q: First?\nA: red' in texts[0] and 'Q: Second?\nA: blue' in texts[1]


@pytest.mark.asyncio
async def test_viewer_attached_at_ask_time_keeps_old_path(gateway):
    from approval import clarify_gateway as clarify_mod
    sid = gateway.sid = gateway.create()
    await gateway.watch(sid)
    route = gateway.authority.sessions[sid].route
    task = asyncio.ensure_future(gateway.produce(sid, 'Pick a colour', 'p1'))
    await async_wait_until(lambda: clarify_mod.get_pending_for_session(route, include_choice_prompts=True),
                           timeout=30, what='the blocking clarify card')
    assert gateway.parked(sid) == ()
    pending = clarify_mod.get_pending_for_session(route, include_choice_prompts=True)
    assert pending is not None
    assert clarify_mod.resolve_gateway_clarify(pending.clarify_id, 'blue')
    await task
    await gateway.settled(sid, 1)
    assert gateway.results[-1].result['outcome'] == 'submitted'
    assert gateway.results[-1].result['responses'][0]['user_response'] == 'blue'
    assert gateway.parked(sid) == ()


@pytest.mark.asyncio
async def test_parked_survives_gateway_restart(gateway):
    sid, _asked = await _park(gateway)
    [row] = gateway.parked(sid)
    await gateway.stop()
    from gateway import session_server_requests
    session_server_requests._open.clear()  # a new process starts with no request in memory
    await gateway.start()
    viewer, resumed = await gateway.watch(sid)
    [request] = resumed['open_requests']
    assert request['id'] == row.request_id
    count = len(gateway.rows(sid))
    await viewer.dispatch(_answer(request, 'red'))
    await gateway.settled(sid, count + 1)
    assert len(gateway.answers(sid)) == 1
    assert gateway.authority.persistence.parked_clarify.get(row.request_id).status == 'answered'


@pytest.mark.asyncio
async def test_parked_double_settle_admits_once(gateway):
    from gateway.session_clarify_park import deliver_answer
    sid, _asked = await _park(gateway)
    first, resumed = await gateway.watch(sid)
    second, _ = await gateway.watch(sid)
    [request] = resumed['open_requests']
    count = len(gateway.rows(sid))
    await first.dispatch(_answer(request, 'red'))
    await second.dispatch(_answer(request, 'blue'))
    await gateway.settled(sid, count + 1)
    # A settle replayed after a restart between the row write and the admission admits nothing new.
    row = gateway.authority.persistence.parked_clarify.get(request['id'])
    await deliver_answer(gateway.authority, row, {'answers': {request['params']['questions'][0]['qid']: 'red'}})
    await gateway.settled(sid, count + 1)
    assert len(gateway.answers(sid)) == 1
    assert len(gateway.rows(sid)) == count + 1


@pytest.mark.asyncio
async def test_room_and_forward_still_decline(gateway):
    forwarded = json.dumps({'source': 'a2a', 'a2a_identity': ['dev', '', 'peer', 'ctx']})
    overrides = (lambda p: replace(p, source='bot_room', platform='bot_room'),
                 lambda p: replace(p, source='a2a', platform='a2a', request_json=forwarded))
    for number, override in enumerate(overrides, start=1):
        gateway.policy_override = override
        sid, asked = await _park(gateway, request_id=f'decline-{number}')
        assert asked.result['outcome'] == 'undelivered' and asked.elapsed < 5
        assert gateway.parked(sid) == ()
