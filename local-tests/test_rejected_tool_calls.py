"""Tests of the port of finding #3 (rejected or never-run tool calls are marked as not run).

The port adds ``agent/tool_rejection.py`` and gives a tool call that never ran a structured status.
The tests show:
 - a command that matches an ``approvals.deny`` pattern (approvals.mode "off") gives a terminal
   result with status ``rejected``, and its compressor summary says ``not run, re-issue`` and
   ``forbidden`` and does not say "ran";
 - a cancelled, timed out or lost call gives ``not run, re-issue if still needed`` only when its
   result states that it did not start, else ``effects unknown, check before you repeat it``;
 - a normal successful terminal result keeps its summary;
 - the plain ``Error executing tool`` text prefix stays, so the ACP adapter detects the failure.
   The ``acp`` package is not in the test venv, so the test reads the ACP check from the source
   of ``acp_adapter/tools.py`` and does not import it.
"""
import ast
import json
import os
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hermes_cli import config as config_mod
from agent.context_compressor import _summarize_tool_result
from agent.context_compressor_prune import fallback_tool_action
from agent.replay_cleanup import _orphan_recovery, _INTERRUPTED_NOTICES, sanitize_replay_history
from agent.tool_rejection import (
    CANCELLED_STATUS,
    ERROR_EXECUTING_TOOL_PREFIX,
    REJECTED_STATUS,
    TIMEOUT_STATUS,
    outcome_result,
)
from agent.tool_executor import _ToolCallRef, _unfinished_tool_result
from run_agent import AIAgent
from session_rules.recovery import DANGLING_NOTICES
from tools import terminal_tool
from tools.context import set_interrupt

DENIED = "rm -rf /srv/data"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeAgent:
    """Only the attributes ``_unfinished_tool_result`` reads."""

    def __init__(self, interrupted):
        self._interrupt_requested = interrupted
        self._tool_interrupt_reason = None


def unfinished(interrupted, timed_out):
    ref = _ToolCallRef("terminal", {"command": "make build"}, "task-1", "call-1", [])
    return _unfinished_tool_result(FakeAgent(interrupted), ref, timed_out=timed_out, timeout_s=30.0,
                                   started=False)[0]


def terminal_args(command):
    return json.dumps({"command": command})


def clear_config_caches():
    config_mod._LOAD_CONFIG_CACHE.clear()
    config_mod._RAW_CONFIG_CACHE.clear()


class DenyPathTest(unittest.TestCase):
    """Other test modules set HERMES_HOME at import, so each test binds its own home with the deny rule."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="hermes-home-")
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write("approvals:\n  mode: \"off\"\n  deny:\n    - \"rm -rf /srv/*\"\n")
        env = patch.dict(os.environ, {"HERMES_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        clear_config_caches()
        self.addCleanup(clear_config_caches)

    def denied_result(self):
        with self.assertRaises(terminal_tool._Rejected) as ctx:
            terminal_tool._run_approval_guards(DENIED, "local", {}, force=False)
        return ctx.exception.result_json

    def test_deny_rule_gives_rejected_status(self):
        payload = json.loads(self.denied_result())
        self.assertEqual(payload["status"], REJECTED_STATUS)
        self.assertIn("approvals.deny", payload["error"])

    def test_deny_summary_says_not_run_and_forbidden(self):
        summary = _summarize_tool_result("terminal", terminal_args(DENIED), self.denied_result())
        self.assertIn("not run, re-issue", summary)
        self.assertIn("forbidden", summary)
        self.assertNotIn("ran `", summary)
        self.assertNotIn("if still needed", summary)

    def test_other_command_is_not_rejected(self):
        verdict = terminal_tool._run_approval_guards("echo hi", "local", {}, force=False)
        self.assertIsInstance(verdict, terminal_tool._ApprovalVerdict)


class NeverRunTest(unittest.TestCase):
    def test_interrupted_call_gets_cancelled_status(self):
        content = unfinished(interrupted=True, timed_out=False)
        self.assertEqual(json.loads(content)["status"], CANCELLED_STATUS)
        summary = _summarize_tool_result("terminal", terminal_args("make build"), content)
        self.assertIn("cancelled: not run, re-issue if still needed", summary)

    def test_timed_out_call_gets_timeout_summary(self):
        content = unfinished(interrupted=False, timed_out=True)
        summary = _summarize_tool_result("terminal", terminal_args("make build"), content)
        self.assertIn("timeout: not run, re-issue if still needed", summary)
        self.assertNotIn("ran `", summary)

    def test_cancelled_status_summary(self):
        content = outcome_result(CANCELLED_STATUS, "[Tool execution cancelled — terminal was skipped. stop]")
        self.assertEqual(json.loads(content)["status"], CANCELLED_STATUS)
        summary = _summarize_tool_result("terminal", terminal_args("make build"), content)
        self.assertIn("cancelled: effects unknown, check before you repeat it", summary)
        self.assertNotIn("ran `", summary)

    def test_timeout_summary(self):
        content = f"{ERROR_EXECUTING_TOOL_PREFIX} 'terminal': timed out after 30.0s"
        summary = _summarize_tool_result("terminal", terminal_args("make build"), content)
        self.assertIn(f"{TIMEOUT_STATUS}: effects unknown, check before you repeat it", summary)

    def test_timeout_status_payload_summary(self):
        content = outcome_result(TIMEOUT_STATUS, "worker gave up")
        summary = _summarize_tool_result("execute_code", json.dumps({"code": "x"}), content)
        self.assertIn("timeout: effects unknown, check before you repeat it", summary)

    def test_orphan_recovery_carries_status(self):
        disposition, content = _orphan_recovery("terminal", _INTERRUPTED_NOTICES)
        self.assertEqual(disposition, "unknown")
        self.assertEqual(json.loads(content)["status"], "unknown")
        summary = _summarize_tool_result("terminal", terminal_args("make build"), content)
        self.assertIn("unknown: effects unknown, check before you repeat it", summary)


class InterruptedWhileRunningTest(unittest.TestCase):
    """A call that had already started may have acted: its summary must not tell the model to issue it again."""

    def setUp(self):
        ref = _ToolCallRef("write_file", {"path": "/tmp/a"}, "task-1", "call-1", [])
        self.content, _duration, self.disposition = _unfinished_tool_result(
            FakeAgent(True), ref, timed_out=False, timeout_s=None, started=True)
        self.args = json.dumps({"path": "/tmp/a"})

    def check(self, summary):
        self.assertIn("effects unknown", summary)
        self.assertNotIn("not run", summary)
        self.assertNotIn("re-issue", summary)
        self.assertNotIn("wrote to", summary)

    def test_prune_summary_says_effects_unknown(self):
        self.assertEqual(self.disposition, "unknown")
        self.check(_summarize_tool_result("write_file", self.args, self.content))

    def test_static_fallback_line_says_effects_unknown(self):
        row = {"role": "tool", "tool_call_id": "call-1", "content": self.content}
        self.check(fallback_tool_action("write_file", self.args, row, self.content))


def summary_of(content):
    return _summarize_tool_result("write_file", json.dumps({"path": "/tmp/a"}), content)


class RouteAssertions(unittest.TestCase):
    def assert_not_run(self, content, status):
        self.assertIn(f"{status}: not run, re-issue if still needed", summary_of(content))

    def assert_unknown(self, content, head):
        summary = summary_of(content)
        self.assertIn(f"{head}: effects unknown, check before you repeat it", summary)
        self.assertNotIn("not run", summary)
        self.assertNotIn("wrote to", summary)


class ConcurrentRoutesTest(RouteAssertions):
    """The results of ``_unfinished_tool_result``, for a started and a never-started slot."""

    def result(self, *, started, interrupted=False, timed_out=False, refused=False):
        ref = _ToolCallRef("write_file", {"path": "/tmp/a"}, "task-1", "call-1", [])
        return _unfinished_tool_result(FakeAgent(interrupted), ref, timed_out=timed_out, timeout_s=30.0,
                                       started=started, refused=refused)[0]

    def test_interrupt(self):
        self.assert_unknown(self.result(started=True, interrupted=True), "interrupted while running")
        self.assert_not_run(self.result(started=False, interrupted=True), "cancelled")

    def test_timeout(self):
        self.assert_unknown(self.result(started=True, timed_out=True), "timeout")
        never = self.result(started=False, timed_out=True)
        self.assertTrue(never.startswith("Error executing tool 'write_file': timed out after 30.0s"))
        self.assert_not_run(never, "timeout")

    def test_thread_lost(self):
        self.assert_unknown(self.result(started=True), "unknown")
        self.assert_not_run(self.result(started=False), "unknown")

    def test_refused_batch(self):
        self.assert_not_run(self.result(started=False, refused=True), "cancelled")


class SequentialRoutesTest(RouteAssertions):
    """Real sequential executor; only the tool handler and the ``pre_tool_call`` hook are replaced,
    to hold a call after or before its start."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="hermes-home-")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        clear_config_caches()
        self.addCleanup(clear_config_caches)
        self.addCleanup(set_interrupt, False)
        self.running, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        tools = [{"type": "function", "function": {
            "name": "write_file", "description": "w", "parameters": {"type": "object", "properties": {}}}}]
        with patch("tools.schemas.get_tool_definitions", return_value=tools), \
                patch("tools.schemas.check_toolset_requirements", return_value={}), \
                patch("agent.process_bootstrap.OpenAI"):
            self.agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                                 quiet_mode=True, skip_context_files=True, skip_memory=True, platform="cli")
        self.agent.client = MagicMock()
        self.messages = []

    def deadline(self, seconds):
        with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write(f"timeouts:\n  tools:\n    sequential_call: {seconds}\n")
        clear_config_caches()

    def run_calls(self, handler, pre_hook=None, count=1):
        calls = [SimpleNamespace(id=f"c{i}", type="function", function=SimpleNamespace(
            name="write_file", arguments='{"path": "/tmp/a", "content": "x"}')) for i in range(count)]
        hook = pre_hook or (lambda _agent, ref: (None, ref.args))
        with patch("tools.calls.handle_function_call", side_effect=handler), \
                patch("agent.tool_executor._pre_tool_block", side_effect=hook):
            self.agent._execute_tool_calls_sequential(
                SimpleNamespace(content="", tool_calls=calls), self.messages, "task-1")
        return [m["content"] for m in self.messages if m.get("role") == "tool"]

    def hold(self, *args, **kwargs):
        self.running.set()
        self.release.wait(30)
        return '{"ok": true}'

    def held_hook(self, _agent, ref):
        self.hold()
        return None, ref.args

    def stop_once_held(self):
        def stop():
            self.running.wait(10)
            self.agent.interrupt()
        thread = threading.Thread(target=stop, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)

    def test_interrupt_after_start(self):
        self.stop_once_held()
        (content,) = self.run_calls(self.hold)
        self.assert_unknown(content, "cancelled")

    def test_interrupt_before_start_and_skipped_sibling(self):
        self.stop_once_held()
        first, second = self.run_calls(self.hold, pre_hook=self.held_hook, count=2)
        self.assert_not_run(first, "cancelled")
        self.assert_not_run(second, "cancelled")

    def test_timeout_after_start(self):
        self.deadline(1.0)
        (content,) = self.run_calls(self.hold)
        self.assertTrue(content.startswith("Error executing tool 'write_file': timed out after 1.0s"))
        self.assert_unknown(content, "timeout")

    def test_timeout_before_start(self):
        self.deadline(1.0)
        (content,) = self.run_calls(self.hold, pre_hook=self.held_hook)
        self.assertTrue(content.startswith("Error executing tool 'write_file': timed out after 1.0s"))
        self.assert_not_run(content, "timeout")

    def test_keyboard_interrupt_separates_the_running_call(self):
        def raise_interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.run_calls(raise_interrupt, count=2)
        running, waiting = [m for m in self.messages if m.get("role") == "tool"]
        self.assert_unknown(running["content"], "interrupted while running")
        self.assertEqual(running["effect_disposition"], "unknown")
        self.assert_not_run(waiting["content"], "cancelled")
        self.assertEqual(waiting["effect_disposition"], "none")


class OrphanAndOldTranscriptTest(RouteAssertions):
    def recovered(self, name, result=None):
        history = [{"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": "{}"}},
            {"id": "c2", "type": "function", "function": {"name": name, "arguments": "{}"}}]}]
        if result is not None:
            history += [{"role": "tool", "tool_call_id": i, "content": result} for i in ("c1", "c2")]
        return [m["content"] for m in sanitize_replay_history(history) if m["role"] == "tool"]

    def test_dangling_and_interrupted_orphans(self):
        for result in (None, "[Command interrupted]"):
            side_effecting, read_only = self.recovered("read_file", result)
            self.assert_unknown(side_effecting, "unknown")
            self.assert_not_run(read_only, "cancelled")

    def test_old_transcripts(self):
        self.assert_unknown(DANGLING_NOTICES[0], "unknown")
        self.assert_not_run(DANGLING_NOTICES[1], "unknown")
        self.assert_unknown("[Tool execution cancelled — write_file was skipped. User interrupt]", "cancelled")
        self.assert_unknown("Error executing tool 'write_file': thread did not return a result", "unknown")
        self.assert_unknown("[Tool execution interrupted — write_file was already running, so its effects "
                            "are unknown.]", "interrupted while running")
        self.assert_not_run("[Tool execution skipped — write_file was not started. User interrupt]", "cancelled")
        self.assert_not_run("Error executing tool 'write_file': Python interpreter is shutting down; "
                            "tool was not started", "cancelled")


class UnchangedTest(unittest.TestCase):
    def test_successful_result_summary_unchanged(self):
        content = json.dumps({"output": "a\nb", "exit_code": 0, "error": None})
        summary = _summarize_tool_result("terminal", terminal_args("ls"), content)
        self.assertEqual(summary, "[terminal] ran `ls` -> exit 0, 2 lines output")

    def test_error_executing_tool_prefix_unchanged(self):
        self.assertEqual(ERROR_EXECUTING_TOOL_PREFIX, "Error executing tool")
        content = unfinished(interrupted=False, timed_out=True)
        self.assertTrue(content.startswith("Error executing tool 'terminal': timed out after 30.0s"))
        with open(os.path.join(REPO, "acp_adapter", "tools.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        failed = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_tool_result_failed")
        prefixes = [
            c.args[0].value for c in ast.walk(failed)
            if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "startswith"
            and c.args and isinstance(c.args[0], ast.Constant)
        ]
        self.assertIn("Error executing tool '", prefixes)
        self.assertTrue(any(content.startswith(p) for p in prefixes))


if __name__ == "__main__":
    unittest.main()
