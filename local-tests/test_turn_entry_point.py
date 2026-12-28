"""Turn through the normal entry point: ``AIAgent.run_conversation`` with a fake provider, no mock of the turn loop.

Cause: the merge of v1.1.x passes ``persist_user_message_uid`` through ``agent/conversation_loop.py``. A fork wrapper
that does not know the name raises ``NameError`` at each chat answer, and no import and no conflict shows it.
"""
import inspect
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from unittest.mock import patch


class _Provider(BaseHTTPRequestHandler):
    """OpenAI-compatible endpoint on 127.0.0.1: answers each chat request with the same text."""

    seen = []

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "fake-model", "object": "model", "context_length": 200000}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(body)
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "fake-model"}
            for choice in ({"index": 0, "delta": {"role": "assistant", "content": "pong-594"}, "finish_reason": None},
                           {"index": 0, "delta": {}, "finish_reason": "stop"}):
                self.wfile.write(b"data: " + json.dumps({**base, "choices": [choice]}).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self._send({"id": "c1", "object": "chat.completion", "created": 1, "model": "fake-model",
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": "pong-594"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}})

    def _send(self, payload):
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TurnEntryPointTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.home.cleanup)
        env = patch.dict(os.environ, {"HERMES_HOME": self.home.name, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        env.start()
        self.addCleanup(env.stop)
        _Provider.seen = []
        self.server = HTTPServer(("127.0.0.1", 0), _Provider)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _agent(self):
        from run_agent import AIAgent
        return AIAgent(base_url=f"http://127.0.0.1:{self.server.server_port}/v1", api_key="test-key", provider="custom",
                       model="fake-model", enabled_toolsets=[], quiet_mode=True, skip_context_files=True,
                       skip_memory=True)

    def test_a_plain_turn_gives_the_answer(self):
        result = self._agent().run_conversation("ping")
        self.assertEqual(result["final_response"], "pong-594")
        self.assertGreaterEqual(len(_Provider.seen), 1)

    def test_a_turn_with_a_message_uid_gives_the_answer(self):
        agent = self._agent()
        self.assertIn("persist_user_message_uid", inspect.signature(agent.run_conversation).parameters)
        result = agent.run_conversation("ping", persist_user_message_uid="0123456789abcdef0123456789abcdef")
        self.assertEqual(result["final_response"], "pong-594")

    def test_a_turn_with_receipts_on_gives_the_answer(self):
        with open(os.path.join(self.home.name, "config.yaml"), "w", encoding="utf-8") as handle:
            handle.write("agent:\n  execution_receipts:\n    enabled: true\n")
        result = self._agent().run_conversation("ping", persist_user_message_uid="fedcba9876543210fedcba9876543210")
        self.assertEqual(result["final_response"], "pong-594")


if __name__ == "__main__":
    unittest.main()
