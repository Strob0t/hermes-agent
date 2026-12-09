# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the opt-in verification gate (port of finding 5b113ca777a4, agent/turn_final_response.py).

A user prompt with an evidence marker (English or Chinese keyword, a file path or a URL) should not end
on a final answer that used no substantive tool call. With ``agent.verification_gate`` on, the first such
no-tool answer is kept as an interim row, 1 system nudge is added and the loop continues. At most 1 nudge
per turn, under the shared continuation counter. ``memory``, ``todo`` and ``skill_manage`` calls are not
evidence. The key is off by default and is read once at agent init. The tests show:
 - default config: a path prompt with a no-tool answer ends the turn as before (no nudge, 1 API call);
 - on: a path prompt with a no-tool answer gets 1 nudge, the loop continues, and a second no-tool answer
   ends the turn (max 1 per turn);
 - on: a turn with a terminal call is not nudged;
 - on: a turn with only a memory call is nudged;
 - on: a Chinese keyword prompt and a URL prompt are nudged;
 - on: a prompt without markers is not nudged;
 - DEFAULT_CONFIG has the key with the value False.

The provider client is a mock (no network); every test has its own temp HERMES_HOME.
"""
import os
import shutil
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

_HOME = tempfile.mkdtemp(prefix="hermes-vgate-")
os.environ["HERMES_HOME"] = _HOME

from run_agent import AIAgent

NUDGE_HEAD = "[System: This user request requires verification"
TOOLS = ("terminal", "memory")
PATH_PROMPT = "what does the function in /srv/app/main.py return?"


def _tool_defs(names):
    return [{"type": "function", "function": {"name": n, "description": n,
                                              "parameters": {"type": "object", "properties": {}}}} for n in names]


def _resp(content, finish_reason="stop", tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish_reason)],
                           model="test/model", usage=None)


def _tool_round(name):
    call = SimpleNamespace(id=f"call_{uuid.uuid4().hex[:8]}", type="function",
                           function=SimpleNamespace(name=name, arguments="{}"))
    return _resp("", "tool_calls", [call])


class VerificationGateCase(unittest.TestCase):
    enabled = None

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-vgate-")
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.home, True)
        if self.enabled is not None:
            with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
                fh.write(f"agent:\n  verification_gate: {str(self.enabled).lower()}\n")
        with patch("tools.schemas.get_tool_definitions", return_value=_tool_defs(TOOLS)), \
                patch("tools.schemas.check_toolset_requirements", return_value={}), \
                patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                            max_iterations=10, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        agent.client = MagicMock()
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.tool_delay = 0
        agent.compression_enabled = False
        agent.save_trajectories = False
        self.agent = agent

    def run_turn(self, stages, user=PATH_PROMPT):
        create = self.agent.client.chat.completions.create
        create.reset_mock()
        create.side_effect = stages
        with patch.object(self.agent, "_persist_session"), \
                patch.object(self.agent, "_save_trajectory"), \
                patch.object(self.agent, "_cleanup_task_resources"), \
                patch("tools.calls.handle_function_call", return_value="result: ok"):
            result = self.agent.run_conversation(user)
        return result, create.call_count

    def nudges(self, result):
        return [m for m in result["messages"]
                if m.get("role") == "user" and str(m.get("content", "")).startswith(NUDGE_HEAD)]


class DefaultConfigTest(VerificationGateCase):
    def test_key_default_is_false(self):
        from hermes_cli.config_defaults import DEFAULT_CONFIG
        self.assertIs(DEFAULT_CONFIG["agent"]["verification_gate"], False)

    def test_default_no_nudge(self):
        result, calls = self.run_turn([_resp("It returns 42.")])
        self.assertEqual(calls, 1)
        self.assertEqual(self.nudges(result), [])
        self.assertEqual(result["final_response"], "It returns 42.")


class EnabledTest(VerificationGateCase):
    enabled = True

    def test_path_prompt_nudged_once_and_continues(self):
        result, calls = self.run_turn([_resp("It returns 42."), _resp("Still 42.")])
        self.assertEqual(calls, 2)
        self.assertEqual(len(self.nudges(result)), 1)
        self.assertEqual(result["final_response"], "Still 42.")

    def test_nudge_then_tool_then_answer(self):
        result, calls = self.run_turn([_resp("It returns 42."), _tool_round("terminal"), _resp("Checked: 7.")])
        self.assertEqual(calls, 3)
        self.assertEqual(len(self.nudges(result)), 1)
        self.assertEqual(result["final_response"], "Checked: 7.")

    def test_terminal_call_not_nudged(self):
        result, calls = self.run_turn([_tool_round("terminal"), _resp("It returns 7.")])
        self.assertEqual(calls, 2)
        self.assertEqual(self.nudges(result), [])
        self.assertEqual(result["final_response"], "It returns 7.")

    def test_memory_only_call_nudged(self):
        result, calls = self.run_turn([_tool_round("memory"), _resp("It returns 42."), _resp("Still 42.")])
        self.assertEqual(calls, 3)
        self.assertEqual(len(self.nudges(result)), 1)

    def test_chinese_keyword_nudged(self):
        result, calls = self.run_turn([_resp("没问题。"), _resp("好的。")], user="帮我检查一下服务状态")
        self.assertEqual(calls, 2)
        self.assertEqual(len(self.nudges(result)), 1)

    def test_url_nudged(self):
        result, calls = self.run_turn([_resp("A page."), _resp("A page.")], user="summarize https://example.com/x")
        self.assertEqual(calls, 2)
        self.assertEqual(len(self.nudges(result)), 1)

    def test_prompt_without_markers_not_nudged(self):
        result, calls = self.run_turn([_resp("Hello there.")], user="tell me a joke")
        self.assertEqual(calls, 1)
        self.assertEqual(self.nudges(result), [])

    def test_flag_resets_next_turn(self):
        self.run_turn([_resp("a"), _resp("b")])
        result, calls = self.run_turn([_resp("c"), _resp("d")])
        self.assertEqual(calls, 2)
        self.assertEqual(len(self.nudges(result)), 1)


if __name__ == "__main__":
    unittest.main()
