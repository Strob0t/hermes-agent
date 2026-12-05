"""Tests of the kanban stop-guard fix for failed terminal calls (agent/kanban_stop.py).

The fix makes ``session_called_kanban_terminal`` match each terminal kanban tool call
(``kanban_complete``, ``kanban_block``, ...) by its id with its ``tool`` result. Only a
result that landed counts as a handoff: a JSON result with an ``error`` key (a refused
call, for example a stale claim) does not count, so the stop guard still nudges the worker.
The tests show:
 - a terminal kanban call with a success result counts;
 - the same call with a JSON error result does not count;
 - a terminal kanban call without a matching result does not count;
 - calls and results of non-kanban tools are ignored.
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agent.kanban_stop import session_called_kanban_terminal


def _call(call_id, name):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}}


def _assistant(*calls):
    return {"role": "assistant", "content": "", "tool_calls": list(calls)}


def _result(call_id, name, content):
    return {"role": "tool", "tool_call_id": call_id, "name": name, "content": content}


class SessionCalledKanbanTerminalTest(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.mkdtemp(prefix="hermes-home-")
        self._env = patch.dict(os.environ, {"HERMES_HOME": self._home})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self._home, ignore_errors=True)

    def test_terminal_call_with_success_result_counts(self):
        messages = [
            {"role": "user", "content": "do the task"},
            _assistant(_call("c1", "kanban_complete")),
            _result("c1", "kanban_complete", json.dumps({"ok": True, "task_id": "t1"})),
        ]
        self.assertTrue(session_called_kanban_terminal(messages))

    def test_terminal_call_with_json_error_result_does_not_count(self):
        messages = [
            {"role": "user", "content": "do the task"},
            _assistant(_call("c1", "kanban_complete")),
            _result("c1", "kanban_complete", json.dumps({"error": "stale claim"})),
        ]
        self.assertFalse(session_called_kanban_terminal(messages))

    def test_error_then_success_retry_counts(self):
        messages = [
            _assistant(_call("c1", "kanban_block")),
            _result("c1", "kanban_block", json.dumps({"error": "bad args"})),
            _assistant(_call("c2", "kanban_block")),
            _result("c2", "kanban_block", json.dumps({"ok": True})),
        ]
        self.assertTrue(session_called_kanban_terminal(messages))

    def test_terminal_call_without_matching_result_does_not_count(self):
        no_result = [_assistant(_call("c1", "kanban_complete"))]
        self.assertFalse(session_called_kanban_terminal(no_result))

        other_id = [
            _assistant(_call("c1", "kanban_complete")),
            _result("zz", "kanban_complete", json.dumps({"ok": True})),
        ]
        self.assertFalse(session_called_kanban_terminal(other_id))

    def test_non_kanban_calls_are_ignored(self):
        messages = [
            _assistant(_call("c1", "terminal"), _call("c2", "kanban_show")),
            _result("c1", "terminal", json.dumps({"output": "ok"})),
            _result("c2", "kanban_show", json.dumps({"ok": True})),
        ]
        self.assertFalse(session_called_kanban_terminal(messages))
        self.assertFalse(session_called_kanban_terminal(None))


if __name__ == "__main__":
    unittest.main()
