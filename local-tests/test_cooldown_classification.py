# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Test of the structured cooldown classification (port of fork-mining finding 8b9192bf7f70).

A provider 429 with the code ``model_cooldown`` (also ``credential_quota``, ``rate_limit_error``) is a
cooldown. The classifier keeps the scope and the reset window; the failed turn result carries
``cooldown_kind`` and ``reset_after``; the one-shot exit trailer of a Kanban worker carries both and
the dispatcher reads them back. No config key: only failed rate-limit turns and Kanban exit
metadata change, and fallback routing is not ported. The provider client is a mock.
"""
import os
import shutil
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ["HERMES_HOME"] = tempfile.mkdtemp(prefix="hermes-cooldown-")

from agent.error_classifier import classify_api_error
from hermes_cli import kanban_db_dispatch as dispatch
from hermes_cli.cli_single_query import _single_query_cooldown_metadata
from hermes_cli.quiet_single_query import KANBAN_WORKER_EXIT_TRAILER, exit_single_query
from run_agent import AIAgent


class CooldownError(Exception):
    def __init__(self, code="model_cooldown", retry_after=120):
        super().__init__(f"429 {code}: all credentials for the model are cooling down")
        self.status_code = 429
        self.body = {"error": {"code": code, "message": "cooling down", "retry_after": retry_after}}
        self.response = SimpleNamespace(status_code=429, headers={"retry-after": str(retry_after)})


class Classifier(unittest.TestCase):
    def test_codes_keep_scope_and_reset(self):
        for code in ("model_cooldown", "credential_quota", "rate_limit_error"):
            with self.subTest(code=code):
                verdict = classify_api_error(CooldownError(code), provider="relay", model="any/model")
                self.assertEqual(verdict.reason.value, "rate_limit")
                self.assertEqual(verdict.error_context["cooldown_kind"], code)
                self.assertTrue(verdict.error_context["cooldown"])
                self.assertAlmostEqual(verdict.error_context["reset_seconds"], 120, delta=1)

    def test_plain_429_has_no_cooldown(self):
        err = Exception("429 slow down")
        err.status_code = 429
        err.body = {}
        self.assertNotIn("cooldown_kind", classify_api_error(err, provider="relay", model="m").error_context)


class TurnAndTrailer(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-cooldown-")
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.home, True)
        with patch("tools.schemas.get_tool_definitions", return_value=[]), \
                patch("tools.schemas.check_toolset_requirements", return_value={}), \
                patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://relay.example/v1",
                            max_iterations=3, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        agent.client = MagicMock()
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.compression_enabled = False
        agent.save_trajectories = False
        self.agent = agent

    def test_failed_turn_carries_cooldown_metadata(self):
        self.agent.client.chat.completions.create.side_effect = CooldownError()
        with patch.object(self.agent, "_persist_session"), patch.object(self.agent, "_save_trajectory"), \
                patch.object(self.agent, "_cleanup_task_resources"), patch("time.sleep"), \
                patch("agent.turn_recovery.interruptible_backoff_sleep", return_value=None):
            result = self.agent.run_conversation("hi")
        self.assertEqual(result.get("failure_reason"), "rate_limit")
        self.assertEqual(result.get("cooldown_kind"), "model_cooldown")
        self.assertGreater(result.get("reset_after"), time.time())
        meta = _single_query_cooldown_metadata(result)
        self.assertEqual(meta["cooldown_kind"], "model_cooldown")

    def test_trailer_round_trip(self):
        reset = time.time() + 600
        with patch.dict(os.environ, {"HERMES_KANBAN_TASK": "t1"}), patch("sys.stderr") as err, \
                self.assertRaises(SystemExit):
            exit_single_query(75, reset_after=reset, cooldown_kind="model_cooldown")
        trailer = "".join(c.args[0] for c in err.write.call_args_list if c.args)
        match = dispatch._EXIT_TRAILER_RE.search(trailer)
        self.assertEqual(match.group("code"), "75")
        self.assertEqual(match.group("cooldown_kind"), "model_cooldown")
        self.assertAlmostEqual(float(match.group("reset_after")), reset, delta=1)
        self.assertTrue(trailer.strip().startswith(KANBAN_WORKER_EXIT_TRAILER))

    def test_old_trailer_still_parses(self):
        match = dispatch._EXIT_TRAILER_RE.search(f"{KANBAN_WORKER_EXIT_TRAILER}75\n")
        self.assertEqual(match.group("code"), "75")
        self.assertIsNone(match.group("cooldown_kind"))


if __name__ == "__main__":
    unittest.main()
