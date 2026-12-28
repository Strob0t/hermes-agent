"""A stdio MCP connection owns only the child that carries its own launch nonce."""
import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from tools.mcp import connection as conn
from tools.mcp import runtime

_CHILD = [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("other_owner", [None, "another-connection"])
def test_stdio_connection_does_not_adopt_a_concurrent_child(monkeypatch, other_owner):
    assert conn._ensure_mcp_sdk()
    real_stdio = conn.stdio_client
    observed = []
    bystanders = []

    @asynccontextmanager
    async def racing_stdio(params, errlog):
        async with real_stdio(params, errlog=errlog) as streams:
            env = dict(os.environ)
            if other_owner is not None:
                env[runtime._STDIO_SPAWN_ID] = other_owner
            bystanders.append(await asyncio.to_thread(
                subprocess.Popen, _CHILD, stdin=subprocess.PIPE, start_new_session=True, env=env))
            yield streams

    monkeypatch.setattr(conn, "stdio_client", racing_stdio)
    monkeypatch.setattr(conn, "_preflight_stdio_command", AsyncMock(return_value=(sys.executable, _CHILD[1:])))
    monkeypatch.setattr(conn, "_connect_inputs", lambda *_: ((sys.executable, {}, None), {}))
    monkeypatch.setattr(conn, "_track_spawned_children", lambda _name, pids: observed.append(set(pids)))
    monkeypatch.setattr(conn, "_release_spawned_children", lambda _name, _pids: None)
    server = conn.MCPServerTask("owned-child-regression")
    monkeypatch.setattr(server, "_serve_session", AsyncMock(return_value="shutdown"))
    try:
        asyncio.run(server._run_stdio({"command": sys.executable}))
        assert observed and observed[0], "the actual MCP child must still be owned"
        assert bystanders[0].pid not in observed[0], "MCP adopted an unrelated child"
        assert bystanders[0].poll() is None
    finally:
        for child in bystanders:
            child.stdin.close()
            child.wait(timeout=10)


def test_spawn_identity_read_failure_never_grants_cleanup_ownership(monkeypatch):
    import psutil

    class UnreadableProcess:
        def environ(self):
            raise psutil.AccessDenied(123)

    monkeypatch.setattr(psutil, "Process", lambda _pid: UnreadableProcess())
    monkeypatch.setattr(runtime, "_snapshot_child_pids", lambda: {123})
    assert runtime._stdio_spawn_pids(set(), "this-connection") == set()
