# type: ignore  # fork test: stubs attributes at runtime
"""Tests of the opt-in context-fill warning (fork finding 1782f79fc848), through an AIAgent turn.

Keys ``compression.warning_enabled`` (default false), ``warning_threshold`` (0.85), ``warning_message``.
 - default config: no warning status, however full the context is;
 - enabled: 1 ``warn`` status at the first turn over the threshold, none at the next turn of the same cycle;
 - enabled: a compaction (``compression_count`` + 1) re-arms it;
 - enabled: below the threshold, no warning.
The provider client is a mock (no network); every test has its own temp HERMES_HOME.
"""
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hermes_cli.config_defaults import DEFAULT_CONFIG

os.environ.setdefault("HERMES_HOME", tempfile.mkdtemp(prefix="hermes-fillwarn-"))
from run_agent import AIAgent

MESSAGE = "Save your work now."


def _resp(content):
    msg = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")], model="test/model", usage=None)


class FillWarningCase(unittest.TestCase):
    config = ""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-fillwarn-")
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.home, True)
        with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write(self.config)
        with patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                            max_iterations=4, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        agent.client = MagicMock()
        agent.client.chat.completions.create.side_effect = lambda **kw: _resp("done")
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.compression_enabled = False
        agent.save_trajectories = False
        self.statuses = []
        agent.status_callback = lambda kind, message: self.statuses.append((kind, message))
        self.agent = agent

    def fill(self, ratio):
        engine = self.agent.context_compressor
        engine.context_length = 100000
        engine.last_prompt_tokens = int(100000 * ratio)

    def turn(self, user="hi"):
        with patch.object(self.agent, "_persist_session"), patch.object(self.agent, "_save_trajectory"), \
                patch.object(self.agent, "_cleanup_task_resources"):
            return self.agent.run_conversation(user)

    def warnings(self):
        return [m for k, m in self.statuses if k == "warn" and "% full" in m]


class DefaultConfig(FillWarningCase):
    def test_default_keys(self):
        comp = DEFAULT_CONFIG["compression"]
        self.assertIs(comp["warning_enabled"], False)
        self.assertEqual(comp["warning_threshold"], 0.85)
        self.assertIsInstance(comp["warning_message"], str)

    def test_no_warning_when_off(self):
        self.fill(0.95)
        self.turn()
        self.assertEqual(self.warnings(), [])


class Enabled(FillWarningCase):
    config = f"compression:\n  warning_enabled: true\n  warning_message: {MESSAGE}\n"

    def test_one_warning_per_cycle(self):
        self.fill(0.9)
        self.turn("one")
        self.assertEqual(len(self.warnings()), 1)
        self.assertIn(MESSAGE, self.warnings()[0])
        self.assertIn("90% full", self.warnings()[0])
        self.fill(0.92)
        self.turn("two")
        self.assertEqual(len(self.warnings()), 1)

    def test_compaction_rearms(self):
        self.fill(0.9)
        self.turn("one")
        self.agent.context_compressor.compression_count += 1
        self.fill(0.9)
        self.turn("two")
        self.assertEqual(len(self.warnings()), 2)

    def test_below_threshold_is_silent(self):
        self.fill(0.5)
        result = self.turn()
        self.assertEqual(self.warnings(), [])
        self.assertEqual(result["final_response"], "done")


if __name__ == "__main__":
    unittest.main()
