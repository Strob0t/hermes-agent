"""MCP per-generation RPC admission, completion fencing and suspect recycle (finding d2f7c23afbc0).

A stdio MCP session is one JSON-RPC stream. The tests show:
 - a reconnect or shutdown closes RPC admission for the retiring generation, also with 0 active RPCs,
   so a call that arrives while the old session is still published is refused with a retryable error;
 - a rebuilt session reopens admission;
 - an RPC bound to a retired generation never returns its payload (normal-return fence) and never leaks
   a raw cancel (delayed-cancellation path), also after the next generation reset the shared flags;
 - a timed-out call marks the connection suspect and the next call recycles it once (``ensure_healthy``);
 - ``tools/list`` in ``_discover_tools`` is bounded by the ``mcp.tool_call`` deadline.
"""
import asyncio

import pytest

from tools.mcp import handlers, models
from tools.mcp.connection import MCPServerTask
from tools.mcp.handlers import _track_inflight_rpc

ALL_OPS = ["tools/call", "resources/list", "resources/read", "prompts/list", "prompts/get"]


class _FakeSession:
    def __init__(self):
        self.ping_calls = 0
        self.list_tools_calls = 0
        self._server = None
        self.locked_during_ping = None

    async def send_ping(self):
        self.ping_calls += 1
        if self._server is not None:
            self.locked_during_ping = self._server._rpc_lock.locked()

    async def list_tools(self):
        self.list_tools_calls += 1
        return []


def _server(name, *, keepalive_interval=0.05):
    server = MCPServerTask(name)
    server._config = {"keepalive_interval": keepalive_interval}
    return server


def _publish(server, session):
    """What ``_serve_session`` does after the handshake: publish, then reopen admission."""
    server.session = session
    server._reconnecting = False
    server._advance_generation()
    server._admission_open = True


# ---------------------------------------------------------------------------
# Bookkeeping
# ---------------------------------------------------------------------------


def test_new_server_starts_open_and_not_suspect():
    server = MCPServerTask("init-test")
    assert server._inflight_tasks == set()
    assert server._reconnecting is False
    assert server._admission_open is True
    assert server._suspect_reason is None


def test_fail_inflight_calls_is_noop_when_nothing_in_flight():
    server = MCPServerTask("noop-test")
    server._fail_inflight_calls("reconnect")
    assert server._reconnecting is False


def test_fail_inflight_calls_cancels_pending_and_flags_teardown():
    server = MCPServerTask("cancel-test")

    async def drive():
        task = asyncio.create_task(asyncio.sleep(3600))
        server._inflight_tasks.add(task)
        await asyncio.sleep(0)
        server._fail_inflight_calls("reconnect")
        assert server._reconnecting is True
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1.0)

    asyncio.run(drive())


@pytest.mark.parametrize("op", ALL_OPS)
def test_track_inflight_rpc_registers_and_discards(op):
    server = MCPServerTask("track-test")

    async def drive():
        seen = {}

        async def _work():
            async with _track_inflight_rpc(server, server.name, op):
                seen["inside"] = set(server._inflight_tasks)

        await asyncio.create_task(_work())
        return seen["inside"]

    assert len(asyncio.run(drive())) == 1
    assert server._inflight_tasks == set()


@pytest.mark.parametrize("op", ALL_OPS)
def test_teardown_cancel_becomes_retryable_error(op):
    server = MCPServerTask(f"teardown-{op}")

    async def drive():
        started = asyncio.Event()

        async def _work():
            async with _track_inflight_rpc(server, server.name, op):
                started.set()
                await asyncio.sleep(3600)

        task = asyncio.create_task(_work())
        await started.wait()
        server._fail_inflight_calls("reconnect")
        with pytest.raises(RuntimeError) as ei:
            await task
        return str(ei.value)

    message = asyncio.run(drive())
    assert "reconnect teardown" in message
    assert "retry the request" in message


def test_external_cancel_is_not_masked_as_retryable():
    server = MCPServerTask("external-cancel")

    async def drive():
        started = asyncio.Event()

        async def _work():
            async with _track_inflight_rpc(server, server.name, "tools/call"):
                started.set()
                await asyncio.sleep(3600)

        task = asyncio.create_task(_work())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(drive())


# ---------------------------------------------------------------------------
# Keepalive vs in-flight RPC (real lifecycle loop)
# ---------------------------------------------------------------------------


def test_lifecycle_probe_runs_when_idle_and_takes_rpc_lock(monkeypatch):
    monkeypatch.setattr(models, "_MIN_KEEPALIVE_INTERVAL", 0.02)
    server = _server("idle-probe", keepalive_interval=0.02)
    fake = _FakeSession()
    fake._server = server
    server.session = fake

    async def drive():
        lifecycle = asyncio.create_task(server._wait_for_lifecycle_event())
        for _ in range(200):
            if fake.ping_calls >= 1:
                break
            await asyncio.sleep(0.01)
        server._shutdown_event.set()
        return await asyncio.wait_for(lifecycle, timeout=5.0)

    assert asyncio.run(drive()) == "shutdown"
    assert fake.ping_calls >= 1
    assert fake.locked_during_ping is True


def test_lifecycle_skips_probe_while_rpc_lock_held(monkeypatch):
    monkeypatch.setattr(models, "_MIN_KEEPALIVE_INTERVAL", 0.02)
    server = _server("skip-when-locked", keepalive_interval=0.02)
    fake = _FakeSession()
    server.session = fake

    async def drive():
        await server._rpc_lock.acquire()
        try:
            lifecycle = asyncio.create_task(server._wait_for_lifecycle_event())
            await asyncio.sleep(0.3)
            assert fake.ping_calls == 0 and fake.list_tools_calls == 0
        finally:
            server._rpc_lock.release()
        server._shutdown_event.set()
        return await asyncio.wait_for(lifecycle, timeout=5.0)

    assert asyncio.run(drive()) == "shutdown"


def test_lifecycle_skips_probe_while_inflight_task_present(monkeypatch):
    monkeypatch.setattr(models, "_MIN_KEEPALIVE_INTERVAL", 0.02)
    server = _server("skip-when-inflight", keepalive_interval=0.02)
    fake = _FakeSession()
    server.session = fake

    async def drive():
        inflight = asyncio.create_task(asyncio.sleep(3600))
        server._inflight_tasks.add(inflight)
        try:
            lifecycle = asyncio.create_task(server._wait_for_lifecycle_event())
            await asyncio.sleep(0.3)
            assert fake.ping_calls == 0 and fake.list_tools_calls == 0
        finally:
            server._inflight_tasks.discard(inflight)
            inflight.cancel()
        server._shutdown_event.set()
        return await asyncio.wait_for(lifecycle, timeout=5.0)

    assert asyncio.run(drive()) == "shutdown"


def test_reconnect_and_shutdown_exits_fail_inflight_calls():
    for event, expected in (("_reconnect_event", "reconnect"), ("_shutdown_event", "shutdown")):
        server = _server(f"exit-{expected}")
        server.session = _FakeSession()

        async def drive():
            task = asyncio.create_task(asyncio.sleep(3600))
            server._inflight_tasks.add(task)
            await asyncio.sleep(0)
            getattr(server, event).set()
            reason = await asyncio.wait_for(server._wait_for_lifecycle_event(), timeout=5.0)
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=1.0)
            return reason

        assert asyncio.run(drive()) == expected


# ---------------------------------------------------------------------------
# Per-generation admission gate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("event,expected", [("_reconnect_event", "reconnect"), ("_shutdown_event", "shutdown")])
def test_lifecycle_exit_closes_admission_with_zero_active_rpcs(event, expected):
    server = _server(f"gen-close-{expected}")
    _publish(server, _FakeSession())
    assert server._admission_open is True

    async def drive():
        getattr(server, event).set()
        return await asyncio.wait_for(server._wait_for_lifecycle_event(), timeout=5.0)

    assert asyncio.run(drive()) == expected
    assert server._admission_open is False


def test_late_call_in_teardown_window_is_refused_not_admitted():
    server = _server("gen-late-refuse")
    ran = {"count": 0}

    class _RetiringSession:
        async def call_tool(self, *a, **k):
            ran["count"] += 1

    retiring = _RetiringSession()
    _publish(server, retiring)

    async def drive():
        server._reconnect_event.set()
        assert await asyncio.wait_for(server._wait_for_lifecycle_event(), timeout=5.0) == "reconnect"
        assert server.session is retiring

        async def _late_call():
            async with _track_inflight_rpc(server, server.name, "tools/call"):
                async with server._rpc_lock:
                    return await server.session.call_tool("x")

        with pytest.raises(RuntimeError) as ei:
            await asyncio.wait_for(asyncio.create_task(_late_call()), timeout=2.0)
        return str(ei.value)

    message = asyncio.run(drive())
    assert ran["count"] == 0
    assert "reconnect" in message and "retry the request" in message
    assert server._inflight_tasks == set()


def test_rebuilt_session_reopens_admission():
    server = _server("gen-reopen")
    _publish(server, _FakeSession())

    async def drive():
        server._reconnect_event.set()
        await asyncio.wait_for(server._wait_for_lifecycle_event(), timeout=5.0)
        assert server._admission_open is False
        _publish(server, _FakeSession())
        assert server._admission_open is True
        ran = {}

        async def _work():
            async with _track_inflight_rpc(server, server.name, "tools/call"):
                ran["ok"] = True

        await asyncio.create_task(_work())
        return ran

    assert asyncio.run(drive()) == {"ok": True}
    assert server._inflight_tasks == set()


def _serve(server, session, monkeypatch):
    """Run ``_serve_session`` up to the first healthy wait; ``seen`` is the state discovery observed."""
    seen = {}

    async def _negotiate(*a, **k):
        return None

    async def _discover():
        seen.update(session=server.session, open=server._admission_open,
                    reconnecting=server._reconnecting, suspect=server._suspect_reason)
        server._shutdown_event.set()

    monkeypatch.setattr(server, "_negotiate_session", _negotiate, raising=False)
    monkeypatch.setattr(server, "_discover_tools", _discover, raising=False)
    monkeypatch.setattr("tools.mcp.connection.install_lenient_output_validation", lambda *a, **k: None)
    assert asyncio.run(server._serve_session(session, 1.0)) == "shutdown"
    return seen


def test_serve_session_publishes_and_reopens_admission(monkeypatch):
    server = _server("serve-session")
    server._admission_open = False
    server._reconnecting = True
    fake = _FakeSession()
    seen = _serve(server, fake, monkeypatch)
    assert seen == {"session": fake, "open": True, "reconnecting": False, "suspect": None}


def test_recycle_closes_admission_before_unpublishing():
    server = _server("recycle-closes")
    _publish(server, _FakeSession())
    server._mark_stdio_recycled("idle_timeout_seconds")
    assert server.session is None
    assert server._admission_open is False


def test_dropped_transport_group_closes_admission_and_sweeps():
    server = _server("group-drop")
    _publish(server, _FakeSession())
    server._ready.set()

    async def drive():
        task = asyncio.create_task(asyncio.sleep(3600))
        server._inflight_tasks.add(task)
        await asyncio.sleep(0)
        assert server._reconnect_or_reraise_group(BaseExceptionGroup("eg", [OSError("drop")])) == "reconnect"
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1.0)

    asyncio.run(drive())
    assert server._admission_open is False
    assert server.session is None


# ---------------------------------------------------------------------------
# Generation ownership: completion fence on both exit paths
# ---------------------------------------------------------------------------


class _ResourceOnlySession:
    async def read_resource(self, uri, *, hold, release, mode):
        hold.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await release.wait()
            if mode == "suppress-and-return":
                return {"contents": "RETIRED-GEN-PAYLOAD-MUST-NOT-ESCAPE"}
            raise


def _drive_across_generation(mode):
    server = _server(f"gen-own-{mode}")
    _publish(server, _ResourceOnlySession())
    hold, release = asyncio.Event(), asyncio.Event()
    box = {}

    async def drive():
        async def _gen_n_read():
            async with _track_inflight_rpc(server, server.name, "resources/read"):
                async with server._rpc_lock:
                    return await server.session.read_resource("res://x", hold=hold, release=release, mode=mode)

        task = asyncio.create_task(_gen_n_read())
        await hold.wait()
        server._reconnect_event.set()
        assert await asyncio.wait_for(server._wait_for_lifecycle_event(), timeout=5.0) == "reconnect"
        _publish(server, _ResourceOnlySession())
        assert server._reconnecting is False
        release.set()
        try:
            box["result"] = await asyncio.wait_for(task, timeout=2.0)
            box["outcome"] = "returned"
        except RuntimeError as exc:
            box["outcome"] = "retryable"
            box["error"] = str(exc)
        except asyncio.CancelledError:
            box["outcome"] = "raw_cancel"

    asyncio.run(drive())
    return server, box


def test_delayed_cancellation_after_next_generation_is_controlled_reconnect():
    server, box = _drive_across_generation("reraise-cancel")
    assert box["outcome"] == "retryable", box
    assert "retry the request" in box["error"]
    assert server._inflight_tasks == set()


def test_normal_return_after_drain_is_fenced():
    server, box = _drive_across_generation("suppress-and-return")
    assert box["outcome"] == "retryable", box
    assert "result" not in box
    assert "retry the request" in box["error"]
    assert server._inflight_tasks == set()


def test_normal_return_of_non_retry_safe_call_is_fenced_with_verify_advice():
    server = _server("gen-fence-write")
    _publish(server, object())

    async def drive():
        with pytest.raises(RuntimeError) as ei:
            async with _track_inflight_rpc(server, server.name, "tools/call x", retry_safe=False):
                server._advance_generation()
        return str(ei.value)

    assert "verify its effect" in asyncio.run(drive())


def test_live_generation_normal_return_is_not_fenced():
    server = _server("gen-live-return")
    _publish(server, object())

    async def drive():
        async with _track_inflight_rpc(server, server.name, "resources/read"):
            return "LIVE-PAYLOAD"

    assert asyncio.run(drive()) == "LIVE-PAYLOAD"
    assert server._inflight_tasks == set()


@pytest.mark.parametrize(
    "op,rpc",
    [("resources/read", "read_resource"), ("resources/list", "list_resources"),
     ("prompts/get", "get_prompt"), ("prompts/list", "list_prompts"), ("tools/call", "call_tool")],
)
def test_every_request_family_is_cancelled_on_teardown(op, rpc):
    server = _server(f"teardown-{rpc}")

    class _Blocking:
        async def _block(self, *a, started, **k):
            started.set()
            await asyncio.sleep(3600)

    session = _Blocking()
    setattr(session, rpc, session._block)
    _publish(server, session)

    async def drive():
        started = asyncio.Event()

        async def _run():
            async with _track_inflight_rpc(server, server.name, op):
                async with server._rpc_lock:
                    return await getattr(server.session, rpc)(started=started)

        task = asyncio.create_task(_run())
        await started.wait()
        assert task in server._inflight_tasks
        server._admission_open = False
        server._fail_inflight_calls("reconnect")
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(task, timeout=2.0)
        assert not server._rpc_lock.locked()

    asyncio.run(drive())


# ---------------------------------------------------------------------------
# Suspect flag and recycle before reuse
# ---------------------------------------------------------------------------


def test_ensure_healthy_is_noop_when_not_suspect():
    server = _server("healthy-noop")
    server.session = object()
    assert server.ensure_healthy() is True
    assert not server._reconnect_event.is_set()


def test_ensure_healthy_recycles_suspect_once_even_with_live_looking_session():
    server = _server("suspect-recycle")
    _publish(server, object())
    server.mark_suspect("tools/call bar timeout")
    assert server.ensure_healthy() is True
    assert server._reconnect_event.is_set()
    assert server._suspect_reason is None
    server._reconnect_event.clear()
    assert server.ensure_healthy() is True
    assert not server._reconnect_event.is_set()


def test_new_session_consumes_the_suspect_flag(monkeypatch):
    server = _server("suspect-consumed")
    server.mark_suspect("reconnect tore down 1 in-flight call(s)")
    seen = _serve(server, _FakeSession(), monkeypatch)
    assert seen["suspect"] is None
    assert server.ensure_healthy() is True
    assert not server._reconnect_event.is_set()


def test_recycle_before_reuse_signals_once_and_ignores_doubles():
    server = _server("reuse-gate")
    server.session = object()
    handlers._recycle_before_reuse(server, server.name, tool_timeout=0.1)
    assert not server._reconnect_event.is_set()

    server.mark_suspect("tools/call baz timeout")
    handlers._recycle_before_reuse(server, server.name, tool_timeout=0.1)
    assert server._reconnect_event.is_set()
    assert server._suspect_reason is None

    class _Double:
        session = object()

    handlers._recycle_before_reuse(_Double(), "double", tool_timeout=0.1)


def test_timeout_marks_connection_suspect(monkeypatch):
    server = _server("timeout-suspect")
    server.session = object()

    def _timeout(*a, **k):
        raise TimeoutError("MCP call timed out after 1.0s")

    monkeypatch.setattr(handlers._loop, "_run_on_mcp_loop", _timeout)
    seen = []
    out = handlers._dispatch(server.name, server, "tools/call t", lambda: None, 1.0, (), seen.append)
    assert "timed out" in out
    assert len(seen) == 1
    assert server._suspect_reason is not None and "tools/call t" in server._suspect_reason


# ---------------------------------------------------------------------------
# tools/list drain is bounded
# ---------------------------------------------------------------------------


def test_discover_tools_bounds_hanging_list_tools(monkeypatch):
    from agent import deadline

    monkeypatch.setattr(deadline, "resolve_timeout", lambda *a, **k: 0.1)
    server = _server("list-drain-hang")

    class _Hanging:
        calls = 0

        async def list_tools(self, *a, **k):
            _Hanging.calls += 1
            await asyncio.sleep(3600)

    server.session = _Hanging()
    monkeypatch.setattr(MCPServerTask, "_register_discovered_tools_if_needed", lambda self: None)

    async def drive():
        with pytest.raises((TimeoutError, asyncio.TimeoutError)):
            await asyncio.wait_for(server._discover_tools(), timeout=5.0)
        assert not server._rpc_lock.locked()

    asyncio.run(drive())
    assert _Hanging.calls == 1


def test_discover_tools_unbounded_when_timeout_is_zero(monkeypatch):
    from agent import deadline

    monkeypatch.setattr(deadline, "resolve_timeout", lambda *a, **k: 0)
    server = _server("list-drain-unbounded")

    class _Page:
        tools = []
        nextCursor = None

    class _Fast:
        async def list_tools(self, *a, **k):
            return _Page()

    server.session = _Fast()
    registered = []
    monkeypatch.setattr(MCPServerTask, "_register_discovered_tools_if_needed", lambda self: registered.append(1))
    asyncio.run(server._discover_tools())
    assert server._tools == []
    assert registered == [1]
