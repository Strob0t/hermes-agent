# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the opt-in steer-defers-tools patch (agent/tool_executor.py), run in the image build.

With ``agent.steer_defers_pending_tools`` on, a pending /steer stops new tool calls from starting.
The sequential, segmented and concurrent executors write one paired 'deferred' tool result for
each call that did not start, and cancel queued concurrent futures. Started tools finish. The key is
off by default: then the executors behave as before and every queued tool runs. The tests show:
 - default config: with a pending steer, all queued tools still run, with no 'deferred' result;
 - on, sequential: the first tool runs, the rest get 'deferred' results;
 - on, segmented: the steer arrives in the first segment, the later segments get 'deferred' results;
 - on, concurrent: a queued future is cancelled and gets a 'deferred' result, the running tool finishes;
 - on, with a steer pending before the concurrent batch: no tool starts, each call has a 'deferred' result;
 - each tool_call id has exactly 1 result in every case;
 - on, with no steer: all tools run, no change;
 - DEFAULT_CONFIG has the key with the value False, and the agent reads it once at init from config.yaml.
The provider client is a mock (no network); tool handlers are patched at ``model_tools.handle_function_call``.
"""
import json
import os
import shutil
import tempfile
import time
import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

_HOME = tempfile.mkdtemp(prefix="hermes-steer-")
os.environ["HERMES_HOME"] = _HOME

from run_agent import AIAgent
import agent.terminal_approval_batch as tab
import agent.tool_executor as te
from hermes_cli.config_defaults import DEFAULT_CONFIG

TOOLS = ("tool_a", "tool_b", "tool_c")
DEFERRED = "Tool execution deferred"


def _tool_defs(names):
    return [{"type": "function", "function": {"name": n, "description": n,
                                              "parameters": {"type": "object", "properties": {}}}} for n in names]


def _call(name, call_id):
    return SimpleNamespace(id=call_id, type="function", function=SimpleNamespace(name=name, arguments="{}"))


def _results(messages):
    return [m for m in messages if m.get("role") == "tool"]


def _ids(messages):
    return sorted(m["tool_call_id"] for m in _results(messages))


def _deferred_ids(messages):
    return sorted(m["tool_call_id"] for m in _results(messages) if DEFERRED in str(m["content"]))


class SteerDefersToolsCase(unittest.TestCase):
    """Each test has its own HERMES_HOME (never ~/.hermes) and its own config.yaml."""

    config_text = None

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-steer-")
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.home, True)
        if self.config_text is not None:
            with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
                fh.write(self.config_text)
        self.agent = self._make_agent()
        self.calls = [_call("tool_a", "c1"), _call("tool_b", "c2"), _call("tool_c", "c3")]
        self.started = []

    def _make_agent(self):
        with patch("tools.schemas.get_tool_definitions", return_value=_tool_defs(TOOLS)), \
                patch("tools.schemas.check_toolset_requirements", return_value={}), \
                patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                            max_iterations=5, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        agent.client = MagicMock()
        agent._cached_system_prompt = "You are helpful."
        agent.compression_enabled = False
        agent.save_trajectories = False
        return agent

    def set_steer(self):
        with self.agent._pending_steer_lock:
            self.agent._pending_steer = "change course"

    def run_batch(self, runner, calls, *, steer_in=None, hold=0.0, **kwargs):
        """Run one batch through the real executor; ``steer_in`` names the tool that sends the steer."""
        def handler(name, args, *a, **kw):
            self.started.append(name)
            if name == steer_in:
                self.set_steer()
                time.sleep(hold)
            return json.dumps({"output": "ok"})

        messages = [{"role": "user", "content": "go"}]
        msg = SimpleNamespace(content="", tool_calls=calls)
        with patch("tools.calls.handle_function_call", side_effect=handler):
            runner(msg, messages, "task-steer", **kwargs)
        return messages


class DefaultOff(SteerDefersToolsCase):
    def test_default_config_key_is_false(self):
        self.assertIs(DEFAULT_CONFIG["agent"]["steer_defers_pending_tools"], False)
        self.assertIs(self.agent.steer_defers_pending_tools, False)

    def test_sequential_runs_all_tools_with_pending_steer(self):
        messages = self.run_batch(self.agent._execute_tool_calls_sequential, self.calls, steer_in="tool_a")
        self.assertEqual(self.started, ["tool_a", "tool_b", "tool_c"])
        self.assertEqual(_deferred_ids(messages), [])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])

    def test_concurrent_runs_all_tools_with_pending_steer(self):
        self.set_steer()
        messages = self.run_batch(self.agent._execute_tool_calls_concurrent, self.calls)
        self.assertEqual(sorted(self.started), ["tool_a", "tool_b", "tool_c"])
        self.assertEqual(_deferred_ids(messages), [])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])


class On(SteerDefersToolsCase):
    def setUp(self):
        super().setUp()
        self.agent.steer_defers_pending_tools = True

    def test_sequential_runs_first_tool_and_defers_the_rest(self):
        messages = self.run_batch(self.agent._execute_tool_calls_sequential, self.calls, steer_in="tool_a")
        self.assertEqual(self.started, ["tool_a"])
        self.assertEqual(_deferred_ids(messages), ["c2", "c3"])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])

    def test_sequential_no_steer_changes_nothing(self):
        messages = self.run_batch(self.agent._execute_tool_calls_sequential, self.calls)
        self.assertEqual(self.started, ["tool_a", "tool_b", "tool_c"])
        self.assertEqual(_deferred_ids(messages), [])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])

    def test_segmented_defers_later_segments(self):
        segments = [("sequential", self.calls[:1]), ("sequential", self.calls[1:2]), ("sequential", self.calls[2:])]
        messages = self.run_batch(partial(te.execute_tool_calls_segmented, self.agent), self.calls,
                                  steer_in="tool_a", segments=segments)
        self.assertEqual(self.started, ["tool_a"])
        self.assertEqual(_deferred_ids(messages), ["c2", "c3"])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])

    def test_concurrent_cancels_queued_future(self):
        # One worker: tool_b is a queued future while tool_a runs and sends the steer.
        with patch.object(te, "_max_workers_for_tool_batch", return_value=1):
            messages = self.run_batch(self.agent._execute_tool_calls_concurrent, self.calls[:2],
                                      steer_in="tool_a", hold=1.5)
        self.assertEqual(self.started, ["tool_a"])
        self.assertEqual(_deferred_ids(messages), ["c2"])
        self.assertEqual(_ids(messages), ["c1", "c2"])

    def test_concurrent_steer_before_batch_starts_no_tool(self):
        self.set_steer()
        messages = self.run_batch(self.agent._execute_tool_calls_concurrent, self.calls)
        self.assertEqual(self.started, [])
        self.assertEqual(_deferred_ids(messages), ["c1", "c2", "c3"])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])

    def test_concurrent_no_steer_changes_nothing(self):
        messages = self.run_batch(self.agent._execute_tool_calls_concurrent, self.calls)
        self.assertEqual(sorted(self.started), ["tool_a", "tool_b", "tool_c"])
        self.assertEqual(_deferred_ids(messages), [])
        self.assertEqual(_ids(messages), ["c1", "c2", "c3"])


class PreparedTerminalSlot(SteerDefersToolsCase):
    """Desktop batches prepare terminal calls ahead; a worker may already have reported the call as blocked."""

    def test_deferral_does_not_report_a_call_that_its_worker_reported(self):
        calls = [_call("terminal", "c1"), _call("terminal", "c2")]
        parsed = [te._parse_tool_call(self.agent, call) for call in calls]
        batch = tab._TerminalBatch(self.agent, [], "task-steer", parsed)
        token = tab._batch.set(batch)
        self.addCleanup(tab._batch.reset, token)
        self.addCleanup(batch.executor.shutdown, wait=False)
        self.assertTrue(batch.slots[1].post_claim.claim())  # the worker of c2 reported "blocked"

        posts, messages = [], []
        with patch.object(te, "_emit_terminal_post_tool_call",
                          lambda _agent, **kw: posts.append((kw["tool_call_id"], kw["status"]))):
            te._append_steer_deferred_tool_results(self.agent, messages, calls, "task-steer")

        self.assertEqual(posts, [("c1", "deferred")])
        self.assertEqual(_deferred_ids(messages), ["c1", "c2"])


class ConfigRead(SteerDefersToolsCase):
    config_text = "agent:\n  steer_defers_pending_tools: true\n"

    def test_agent_reads_the_key_at_init(self):
        self.assertIs(self.agent.steer_defers_pending_tools, True)
        messages = self.run_batch(self.agent._execute_tool_calls_sequential, self.calls, steer_in="tool_a")
        self.assertEqual(self.started, ["tool_a"])
        self.assertEqual(_deferred_ids(messages), ["c2", "c3"])


def tearDownModule():
    shutil.rmtree(_HOME, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
