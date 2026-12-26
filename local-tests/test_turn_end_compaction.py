# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the local turn-end compaction patch, run in the image build.

The patch adds an opt-in pass (``compression.turn_end``, default false) to ``finalize_turn``.
After a completed reply is persisted, the same threshold trigger and guards as the turn-start
preflight run once more. On a real rewrite the transcript is persisted again. The pass spends
from the same per-turn cap (``agent._turn_preflight_passes`` + ``compression_attempts``). The
tests show:
 - with the default config, no compaction runs after the turn and there is one persist;
 - on and above the threshold, one compaction runs after the reply and the transcript is
   persisted a second time;
 - below the threshold, nothing runs;
 - when the shared pass cap is spent, no second pass runs in the same turn;
 - an exception in the compaction does not fail the turn and the reply is kept.
"""
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

_TMP_HOME = tempfile.TemporaryDirectory()
os.environ["HERMES_HOME"] = _TMP_HOME.name

from agent.turn_finalizer import finalize_turn
from hermes_cli.config_defaults import DEFAULT_CONFIG
from run_agent import AIAgent

THRESHOLD = 1000
BIG = "word " * 4000
SMALL = "ok"


def make_messages(text):
    rows = [{"role": "user", "content": "q0"}, {"role": "assistant", "content": text}]
    for i in range(1, 4):
        rows += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": text}]
    return rows


class FakeCompressor:
    protect_first_n = 1
    protect_last_n = 1
    context_length = 100000
    threshold_tokens = THRESHOLD

    def should_compress(self, tokens):
        return tokens >= self.threshold_tokens

    def should_defer_preflight_to_real_usage(self, rough_tokens):
        return False  # the ContextEngine default

    def get_active_compression_failure_cooldown(self, *, refresh=False):
        return None  # the ContextEngine default


class TurnEndCompactionTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        os.environ["HERMES_HOME"] = home.name
        self.addCleanup(os.environ.__setitem__, "HERMES_HOME", _TMP_HOME.name)

    def make_agent(self, turn_end):
        agent = AIAgent(
            model="openai/gpt-4o-mini", provider="openrouter", api_key="sk-dummy",
            base_url="https://openrouter.ai/api/v1", quiet_mode=True,
            skip_context_files=True, skip_memory=True, platform="cli",
        )
        agent._spawn_background_review = MagicMock()
        agent._save_trajectory = MagicMock()
        agent._cleanup_task_resources = MagicMock()
        agent._persist_session = MagicMock()
        agent._session_messages = []
        agent._file_mutation_verifier_enabled = lambda: False
        agent.clear_interrupt = MagicMock()
        agent._stream_callback = None
        agent._sync_external_memory_for_turn = MagicMock()
        agent.iteration_budget = SimpleNamespace(remaining=100, used=5, max_total=100)
        agent.max_iterations = 50
        agent._emit_status = MagicMock()
        agent._safe_print = MagicMock()
        agent._apply_persist_user_message_override = MagicMock()
        agent._turn_preflight_display_snapshot = None
        agent._turn_received_provider_response = False
        agent._turn_failed_file_mutations = {}
        agent._db_flush_scan_prefix = None
        agent.tools = []
        agent.context_compressor = FakeCompressor()
        agent.compression_enabled = True
        agent.compression_turn_end = turn_end
        agent.max_compression_attempts = 3
        agent._turn_preflight_passes = 0
        agent._cached_system_prompt = "sys"
        self.compress_calls = []

        def compress(messages, system_message, approx_tokens=None, task_id=None):
            self.compress_calls.append(approx_tokens)
            return [dict(messages[0]), {"role": "assistant", "content": "summary"}, dict(messages[-1])], "sys"

        agent._compress_context = compress
        return agent

    def finish(self, agent, text, compression_attempts=0):
        messages = make_messages(text)
        result = finalize_turn(
            agent, final_response="done", api_call_count=1, interrupted=False, failed=False,
            messages=messages, conversation_history=[], effective_task_id="t", turn_id="turn",
            user_message="q3", original_user_message="q3", _should_review_memory=False,
            _turn_exit_reason="text_response(1)", system_message=None,
            compression_attempts=compression_attempts, turn_end_compaction=agent.compression_turn_end,
        )
        return result, messages

    def test_default_config_is_off(self):
        self.assertIs(DEFAULT_CONFIG["compression"]["turn_end"], False)
        agent = self.make_agent(turn_end=False)
        _, messages = self.finish(agent, BIG)
        self.assertEqual(self.compress_calls, [])
        self.assertEqual(agent._persist_session.call_count, 1)
        self.assertEqual(len(messages), 8)

    def test_above_threshold_compacts_after_reply_and_persists_again(self):
        agent = self.make_agent(turn_end=True)
        result, messages = self.finish(agent, BIG)
        self.assertEqual(len(self.compress_calls), 1)
        self.assertGreaterEqual(self.compress_calls[0], THRESHOLD)
        self.assertEqual(agent._persist_session.call_count, 2)
        self.assertEqual(len(messages), 3)
        self.assertEqual(result["final_response"], "done")

    def test_an_agent_without_a_session_db_still_compacts_the_host_list(self):
        agent = self.make_agent(turn_end=True)
        agent._persist_session = MagicMock(return_value=None)
        result, messages = self.finish(agent, BIG)
        self.assertEqual(len(self.compress_calls), 1)
        self.assertEqual(len(messages), 3)
        self.assertEqual(result["final_response"], "done")

    def test_below_threshold_does_nothing(self):
        agent = self.make_agent(turn_end=True)
        self.finish(agent, SMALL)
        self.assertEqual(self.compress_calls, [])
        self.assertEqual(agent._persist_session.call_count, 1)

    def test_shared_pass_cap_stops_a_second_pass(self):
        agent = self.make_agent(turn_end=True)
        agent._turn_preflight_passes = 3
        self.finish(agent, BIG)
        self.assertEqual(self.compress_calls, [])
        self.assertEqual(agent._persist_session.call_count, 1)
        agent = self.make_agent(turn_end=True)
        agent._turn_preflight_passes = 1
        self.finish(agent, BIG, compression_attempts=2)
        self.assertEqual(self.compress_calls, [])

    def test_exception_in_compaction_does_not_fail_the_turn(self):
        agent = self.make_agent(turn_end=True)

        def boom(*args, **kwargs):
            raise RuntimeError("summarizer down")

        agent._compress_context = boom
        result, messages = self.finish(agent, BIG)
        self.assertEqual(result["final_response"], "done")
        self.assertEqual(len(messages), 8)
        self.assertEqual(agent._persist_session.call_count, 1)


class TurnEndCompactionThroughTheLoopTest(unittest.TestCase):
    """compression.turn_end in config.yaml reaches the turn-end pass through a whole AIAgent turn."""

    def run_turn(self, turn_end):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {"HERMES_HOME": home.name})
        env.start()
        self.addCleanup(env.stop)
        with open(os.path.join(home.name, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write(f"compression:\n  enabled: true\n  turn_end: {'true' if turn_end else 'false'}\n")
        with patch("agent.process_bootstrap.OpenAI"):
            agent = AIAgent(api_key="test-key-1234567890", base_url="https://openrouter.ai/api/v1",
                            max_iterations=4, quiet_mode=True, skip_context_files=True,
                            skip_memory=True, platform="cli")
        msg = SimpleNamespace(content="done", tool_calls=None)
        reply = SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                                model="test/model", usage=None)
        agent.client = MagicMock()
        agent.client.chat.completions.create.side_effect = lambda **kw: reply
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.save_trajectories = False
        agent.context_compressor.context_length = 100000
        agent.context_compressor.threshold_tokens = THRESHOLD
        calls = []

        def compress(messages, system_message, **kwargs):
            calls.append(len(messages))
            return [dict(messages[0]), {"role": "assistant", "content": "summary"}, dict(messages[-1])], "sys"

        agent._compress_context = compress
        with patch.object(agent, "_persist_session", return_value=None), \
                patch.object(agent, "_save_trajectory"), patch.object(agent, "_cleanup_task_resources"):
            result = agent.run_conversation("q4", conversation_history=make_messages(BIG))
        return agent, calls, result

    def test_config_opt_in_compacts_at_the_turn_end(self):
        agent, calls, result = self.run_turn(turn_end=True)
        self.assertIs(agent.compression_turn_end, True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["final_response"], "done")

    def test_config_default_does_not_compact_at_the_turn_end(self):
        agent, calls, _ = self.run_turn(turn_end=False)
        self.assertIs(agent.compression_turn_end, False)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
