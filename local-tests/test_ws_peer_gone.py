"""Tests of the WS peer-gone patch (finding 18418fad64c6), run in the image build.

A client that closes the socket with an RPC still in flight made the reply fail, and the gateway
logged it as a fault: a warning from ``WSTransport._safe_send_many`` and ``handle_ws._reply``, and a
full ``receive_failed`` exception log from the read loop. The patch adds ``_peer_gone`` (Starlette
``WebSocketState.DISCONNECTED`` on the client or application side) and the ``WSTransport.peer_gone``
flag: such a departure is logged at debug level and recorded as ``client_disconnect(peer_gone)``.
The tests show:
 - a send to a disconnected socket logs at debug (no warning) and sets ``peer_gone``;
 - in ``handle_ws``, a reply to a departed client closes with ``client_disconnect(peer_gone)``
   and no warning or error;
 - a send error on a connected socket still logs a warning and leaves ``peer_gone`` False;
 - a normal send is unchanged.
"""
import asyncio
import logging
import os
import tempfile
import unittest
from unittest.mock import patch

_IMPORT_HOME = tempfile.TemporaryDirectory(prefix="hermes-ws-peer-gone-import-")
with patch.dict(os.environ, {"HERMES_HOME": _IMPORT_HOME.name}):
    from starlette.websockets import WebSocketState

    from tui_gateway import server
    from tui_gateway import ws as ws_mod


class FakeWS:
    """Records sends. After ``fail_after`` good sends, each send raises; ``depart`` marks the client gone."""

    def __init__(self, fail_after=None, depart=False, frames=()):
        self.sent = []
        self.fail_after = fail_after
        self.depart = depart
        self.frames = list(frames)
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED

    async def accept(self):
        pass

    async def send_text(self, line):
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            if self.depart:
                self.client_state = WebSocketState.DISCONNECTED
                self.application_state = WebSocketState.DISCONNECTED
                raise RuntimeError("Unexpected ASGI message 'websocket.send', after sending 'websocket.close'")
            raise RuntimeError("socket write failed")
        self.sent.append(line)

    async def receive_text(self):
        if self.frames:
            return self.frames.pop(0)
        if self.client_state is WebSocketState.DISCONNECTED:
            raise RuntimeError('WebSocket is not connected. Need to call "accept" first.')
        raise ws_mod._WebSocketDisconnect()

    async def close(self):
        pass


class _Base(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory(prefix="hermes-ws-peer-gone-")
        self.addCleanup(self._home.cleanup)
        env = patch.dict(os.environ, {"HERMES_HOME": self._home.name})
        env.start()
        self.addCleanup(env.stop)


class TransportSendTests(_Base):
    def _send(self, fake):
        async def run():
            transport = ws_mod.WSTransport(fake, asyncio.get_running_loop(), peer="test-peer")
            ok = await transport.write_async({"jsonrpc": "2.0", "result": {"ok": True}, "id": 1})
            return transport, ok

        with self.assertLogs(ws_mod._log, level=logging.DEBUG) as logs:
            ws_mod._log.debug("marker")
            transport, ok = asyncio.run(run())
        return transport, ok, logs.records

    def test_send_to_departed_peer_logs_debug_and_sets_peer_gone(self):
        transport, ok, records = self._send(FakeWS(fail_after=0, depart=True))
        self.assertFalse(ok)
        self.assertTrue(transport.peer_gone)
        self.assertEqual([r for r in records if r.levelno >= logging.WARNING], [])
        self.assertTrue(any("peer already gone" in r.getMessage() and r.levelno == logging.DEBUG for r in records))

    def test_send_error_on_connected_socket_still_warns(self):
        transport, ok, records = self._send(FakeWS(fail_after=0, depart=False))
        self.assertFalse(ok)
        self.assertFalse(transport.peer_gone)
        warnings = [r for r in records if r.levelno == logging.WARNING]
        self.assertTrue(any("ws send failed" in r.getMessage() for r in warnings))

    def test_normal_send_is_unchanged(self):
        fake = FakeWS()
        transport, ok, records = self._send(fake)
        self.assertTrue(ok)
        self.assertFalse(transport.peer_gone)
        self.assertFalse(transport.closed)
        self.assertEqual(len(fake.sent), 1)
        self.assertIn('"id": 1', fake.sent[0].replace('"id":1', '"id": 1'))
        self.assertEqual([r for r in records if r.levelno >= logging.WARNING], [])


class HandleWsTests(_Base):
    def setUp(self):
        super().setUp()
        for name, value in (
            ("_start_backend_heartbeat_refresher", lambda: None),
            ("_schedule_startup_orphan_sweep", lambda: None),
            ("_start_cache_expiry_compactor", lambda: None),
            ("resolve_skin", lambda: "default"),
            ("_ensure_skin_watcher", lambda: None),
            ("_ensure_lease_watcher", lambda: None),
            ("register_live_transport", lambda *_a, **_k: None),
            ("unregister_live_transport", lambda *_a, **_k: None),
            ("_release_wake_for_transport", lambda *_a, **_k: None),
            ("_close_sessions_for_transport", lambda *_a, **_k: (0, 0)),
        ):
            p = patch.object(server, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(ws_mod, "_note_dashboard_client_activity", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def _run(self, fake):
        with self.assertLogs(ws_mod._log, level=logging.DEBUG) as logs:
            asyncio.run(asyncio.wait_for(ws_mod.handle_ws(fake), timeout=10))
        closed = [r.getMessage() for r in logs.records if r.getMessage().startswith("ws closed")]
        self.assertEqual(len(closed), 1)
        return closed[0], logs.records

    def test_reply_to_departed_client_is_a_disconnect(self):
        ping = '{"jsonrpc":"2.0","method":"gateway.ping","id":7}'
        fake = FakeWS(fail_after=1, depart=True, frames=[ping])
        closed, records = self._run(fake)
        self.assertIn("reason=client_disconnect(peer_gone)", closed)
        self.assertEqual([r.getMessage() for r in records if r.levelno >= logging.WARNING], [])

    def test_reply_failure_on_connected_socket_still_warns(self):
        ping = '{"jsonrpc":"2.0","method":"gateway.ping","id":8}'
        fake = FakeWS(fail_after=1, depart=False, frames=[ping])
        closed, records = self._run(fake)
        self.assertIn("reason=send_failed_after_heartbeat", closed)
        warnings = [r.getMessage() for r in records if r.levelno == logging.WARNING]
        self.assertTrue(any("ws heartbeat reply send failed" in m for m in warnings))

    def test_normal_ping_reply_is_unchanged(self):
        ping = '{"jsonrpc":"2.0","method":"gateway.ping","id":9}'
        fake = FakeWS(frames=[ping])
        closed, records = self._run(fake)
        self.assertEqual(len(fake.sent), 2)
        self.assertIn('"ok"', fake.sent[1])
        self.assertIn("reason=client_disconnect(code=", closed)
        self.assertEqual([r.getMessage() for r in records if r.levelno >= logging.WARNING], [])


if __name__ == "__main__":
    unittest.main()
