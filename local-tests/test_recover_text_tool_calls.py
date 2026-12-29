# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Test of the opt-in text tool-call recovery (port of fork-mining finding 6b44f1a5996a).

Key ``agent.recover_text_tool_calls`` (default off). A mock provider answers with
``<tool_call>{"name": ..., "arguments": {...}}</tool_call>`` as text. On, the turn runs the tool and
continues; off, no tool runs. An unknown tool name is never recovered. The ids of the
recovered calls are the same on each run. The provider client is a mock.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="hermes-text-tool-")

from run_agent import AIAgent

CALL = '<tool_call>{"name": "web_search", "arguments": {"query": "x"}}</tool_call>'
TOOLS = ("web_search",)


def _resp(content):
    msg = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                           model="test/model", usage=None)


class TextToolCallCase(unittest.TestCase):
    value = None

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-text-tool-")
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.home, True)
        if self.value is not None:
            with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
                fh.write(f"agent:\n  recover_text_tool_calls: {self.value}\n")
        defs = [{"type": "function", "function": {"name": n, "description": n,
                                                  "parameters": {"type": "object", "properties": {}}}} for n in TOOLS]
        with patch("tools.schemas.get_tool_definitions", return_value=defs), \
                patch("tools.schemas.check_toolset_requirements", return_value={}), \
                patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                            max_iterations=6, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        agent.client = MagicMock()
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.tool_delay = 0
        agent.compression_enabled = False
        agent.save_trajectories = False
        self.agent = agent

    def run_turn(self, stages):
        create = self.agent.client.chat.completions.create
        create.reset_mock()
        create.side_effect = stages
        with patch.object(self.agent, "_persist_session"), patch.object(self.agent, "_save_trajectory"), \
                patch.object(self.agent, "_cleanup_task_resources"), \
                patch("tools.calls.handle_function_call", return_value="result: ok") as handler:
            result = self.agent.run_conversation("find x")
        return result, create.call_count, handler

    @staticmethod
    def call_rows(result):
        return [m for m in result["messages"] if m.get("role") == "assistant" and m.get("tool_calls")]


class Default(TextToolCallCase):
    def test_text_call_is_final_answer(self):
        result, _, handler = self.run_turn([_resp(CALL), _resp("unused")])
        self.assertEqual(handler.call_count, 0)
        self.assertEqual(self.call_rows(result), [])


class ExplicitFalse(Default):
    value = "false"


class Enabled(TextToolCallCase):
    value = "true"

    def test_text_call_runs_tool_and_turn_continues(self):
        result, calls, handler = self.run_turn([_resp("Looking. " + CALL), _resp("Found it.")])
        self.assertEqual(calls, 2)
        self.assertEqual(handler.call_count, 1)
        self.assertEqual(result["final_response"], "Found it.")
        row = self.call_rows(result)[0]
        self.assertEqual(row["tool_calls"][0]["function"]["name"], "web_search")
        self.assertEqual(json.loads(row["tool_calls"][0]["function"]["arguments"]), {"query": "x"})
        self.assertNotIn("<tool_call>", str(row["content"]))

    def test_unknown_tool_is_not_recovered(self):
        text = '<tool_call>{"name": "rm_everything", "arguments": {}}</tool_call>'
        result, _, handler = self.run_turn([_resp(text), _resp("unused")])
        self.assertEqual(handler.call_count, 0)
        self.assertEqual(self.call_rows(result), [])

    def test_call_ids_are_stable(self):
        first, _, _ = self.run_turn([_resp(CALL), _resp("done")])
        second, _, _ = self.run_turn([_resp(CALL), _resp("done")])
        self.assertEqual(self.call_rows(first)[0]["tool_calls"][0]["id"],
                         self.call_rows(second)[0]["tool_calls"][0]["id"])

    def test_import_does_not_load_openai(self):
        code = "import sys, agent.turn_response_check; sys.exit(int('openai' in sys.modules))"
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=root, check=False, timeout=60).returncode, 0)


if __name__ == "__main__":
    unittest.main()
