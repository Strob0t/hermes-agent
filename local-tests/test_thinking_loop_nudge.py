# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Test of the opt-in thinking-loop nudge (reduced port of fork-mining finding 8be10f2a5cc3).

Key ``agent.thinking_loop_nudge`` (default off). A mock provider answers with a reply whose
reasoning repeats itself. On, the reply stays as an interim row, 1 nudge row follows and the loop
continues; at most 2 nudges per turn. Off, the turn ends on the reply. The provider client is a mock.
"""
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="hermes-thinking-loop-")

from agent.thinking_loop import THINKING_LOOP_NUDGE
from run_agent import AIAgent

LOOP = ("Let me check the config file and see what the setting says about the timeout value here.\n\n"
        "Let me check the config file and see what the setting says about the timeout value again.\n\n"
        "Let me check the config file and see what the setting says about the timeout value once more.")
CLEAN = "First read the config.\n\nThe parser then fails on a missing key, which explains the crash."


def _resp(reasoning, content="done"):
    msg = SimpleNamespace(content=content, tool_calls=None, reasoning=reasoning, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                           model="test/model", usage=None)


class ThinkingLoopCase(unittest.TestCase):
    value = None

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-thinking-loop-")
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.home, True)
        if self.value is not None:
            with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
                fh.write(f"agent:\n  thinking_loop_nudge: {self.value}\n")
        with patch("tools.schemas.get_tool_definitions", return_value=[]), \
                patch("tools.schemas.check_toolset_requirements", return_value={}), \
                patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                            max_iterations=8, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        agent.client = MagicMock()
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.compression_enabled = False
        agent.save_trajectories = False
        self.agent = agent

    def run_turn(self, stages):
        create = self.agent.client.chat.completions.create
        create.reset_mock()
        create.side_effect = stages
        with patch.object(self.agent, "_persist_session"), patch.object(self.agent, "_save_trajectory"), \
                patch.object(self.agent, "_cleanup_task_resources"):
            result = self.agent.run_conversation("why does it crash?")
        return result, create.call_count

    @staticmethod
    def nudges(result):
        return [m for m in result["messages"] if m.get("role") == "user" and m.get("content") == THINKING_LOOP_NUDGE]


class Default(ThinkingLoopCase):
    def test_loop_ends_turn(self):
        result, calls = self.run_turn([_resp(LOOP), _resp(CLEAN, "unused")])
        self.assertEqual(calls, 1)
        self.assertEqual(self.nudges(result), [])


class ExplicitFalse(Default):
    value = "false"


class Enabled(ThinkingLoopCase):
    value = "true"

    def test_loop_gets_one_nudge_and_continues(self):
        result, calls = self.run_turn([_resp(LOOP), _resp(CLEAN, "The key is missing.")])
        self.assertEqual(calls, 2)
        self.assertEqual(result["final_response"], "The key is missing.")
        self.assertEqual(len(self.nudges(result)), 1)

    def test_at_most_two_nudges(self):
        result, calls = self.run_turn([_resp(LOOP), _resp(LOOP), _resp(LOOP), _resp(LOOP, "unused")])
        self.assertEqual(calls, 3)
        self.assertEqual(len(self.nudges(result)), 2)

    def test_clean_reasoning_is_not_nudged(self):
        result, calls = self.run_turn([_resp(CLEAN, "The key is missing."), _resp(LOOP, "unused")])
        self.assertEqual(calls, 1)
        self.assertEqual(self.nudges(result), [])

    def test_nudge_row_is_stable(self):
        first, _ = self.run_turn([_resp(LOOP), _resp(CLEAN, "ok")])
        second, _ = self.run_turn([_resp(LOOP), _resp(CLEAN, "ok")])
        rows = lambda r: [(m["role"], m["content"]) for m in r["messages"] if m["role"] != "system"]
        self.assertEqual(rows(first), rows(second))


if __name__ == "__main__":
    unittest.main()
