"""``model.aux_aliases`` maps a virtual main model to a wire alias for auxiliary calls.

Real data path: a temp ``HERMES_HOME`` with a ``config.yaml`` and a local OpenAI-compatible
HTTP server that records each request body.
"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ANSWER = "alias-check answer"
ALIASES = "  aux_aliases: {auto: tier-medium, auto-medium: tier-medium, auto-strong: tier-medium, auto-frei: frei}\n"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.rstrip("/") != "/v1/chat/completions":
            self.send_response(404)
            self.end_headers()
            return
        payload = json.loads(body or b"{}")
        self.server.bodies.append(payload)
        out = json.dumps({
            "id": "chatcmpl-1", "object": "chat.completion", "created": 1,
            "model": payload.get("model", ""),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": ANSWER}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


class _FailingHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.hits += 1
        out = b'{"error": {"message": "upstream failure", "type": "server_error"}}'
        self.send_response(500)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


class AuxMainModelAliasTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.bodies = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        saved = {k: os.environ.get(k) for k in ("HERMES_HOME", "NO_PROXY", "no_proxy")}
        self.addCleanup(self._restore_env, saved)
        os.environ["HERMES_HOME"] = self.home.name
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        from agent.auxiliary_client import cleanup_stale_async_clients, shutdown_cached_clients
        self.addCleanup(shutdown_cached_clients)
        self.addCleanup(cleanup_stale_async_clients)
        self.runtime = {"model": "auto", "provider": "custom", "base_url": self.base_url, "api_key": "x"}

    @staticmethod
    def _restore_env(saved):
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _write_config(self, model_extra: str = "", extra: str = ""):
        text = "model:\n  provider: bifrost\n  default: auto\n" + model_extra + extra
        Path(self.home.name, "config.yaml").write_text(text, encoding="utf-8")

    def _recorded_model(self):
        self.assertEqual(len(self.server.bodies), 1, self.server.bodies)
        return self.server.bodies[0]["model"]

    def test_side_question_uses_alias(self):
        self._write_config(ALIASES)
        from agent.side_question import answer_side_question
        answer = answer_side_question("what?", [], parent_agent=None, main_runtime=self.runtime)
        self.assertEqual(self._recorded_model(), "tier-medium")
        self.assertEqual(answer, ANSWER)

    def test_side_question_without_aliases_keeps_main_model(self):
        self._write_config()
        from agent.side_question import answer_side_question
        answer_side_question("what?", [], parent_agent=None, main_runtime=self.runtime)
        self.assertEqual(self._recorded_model(), "auto")

    def test_compression_call_llm_uses_alias(self):
        self._write_config(ALIASES)
        from agent.auxiliary_client import call_llm
        call_llm(task="compression", messages=[{"role": "user", "content": "summarize"}],
                 main_runtime=dict(self.runtime))
        self.assertEqual(self._recorded_model(), "tier-medium")

    def test_explicit_task_model_wins_over_alias(self):
        extra = ("auxiliary:\n  side_question:\n    provider: custom\n"
                 f"    base_url: {self.base_url}\n    api_key: x\n    model: explicit-model\n")
        self._write_config(ALIASES, extra)
        from agent.side_question import answer_side_question
        answer_side_question("what?", [], parent_agent=None, main_runtime=self.runtime)
        self.assertEqual(self._recorded_model(), "explicit-model")

    def test_main_agent_fallback_uses_alias(self):
        failing = ThreadingHTTPServer(("127.0.0.1", 0), _FailingHandler)
        failing.hits = 0
        threading.Thread(target=failing.serve_forever, daemon=True).start()
        self.addCleanup(failing.server_close)
        self.addCleanup(failing.shutdown)
        failing_url = f"http://127.0.0.1:{failing.server_address[1]}/v1"
        text = (f"model:\n  provider: custom\n  base_url: {self.base_url}\n  api_key: x\n  default: auto\n"
                "  aux_aliases: {auto: tier-medium}\n"
                f"auxiliary:\n  compression:\n    provider: custom\n    base_url: {failing_url}\n"
                "    api_key: x\n    model: failing-model\n")
        Path(self.home.name, "config.yaml").write_text(text, encoding="utf-8")
        from agent.auxiliary_client import call_llm
        call_llm(task="compression", messages=[{"role": "user", "content": "summarize"}])
        self.assertGreaterEqual(failing.hits, 1)
        self.assertEqual(self._recorded_model(), "tier-medium")


if __name__ == "__main__":
    unittest.main()
