"""Tests of the opt-in concise-output port (fork finding 0273e533566e).

The patch adds two opt-in behaviors. Both are OFF by default:
 - ``agent.concise_output_guidance``: the system prompt gets the TONE_AND_STYLE_GUIDANCE and
   OUTPUT_EFFICIENCY_GUIDANCE blocks directly after the identity, but not for messaging platforms
   (MESSAGING_PLATFORMS) and not for cron. The key is read once at agent init.
 - ``display.inference_timer``: the CLI status bar shows the total and the last inference time.
The tests show:
 - with the default config, the stable prompt tier of a cli agent and of a telegram agent is the
   same as the tier with the blocks removed, and contains neither block;
 - with the key on, the cli prompt has both blocks right after the identity, and a telegram agent
   and a cron agent do not;
 - the status bar text shows the total and last time when the timer is on and not when it is off.
The tests use a temp HERMES_HOME per test and build real agents (no network call).
"""
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace


_TMP_BASE = tempfile.gettempdir()


class TempHome(unittest.TestCase):
    def setUp(self):
        self._old_home = os.environ.get("HERMES_HOME")
        self._old_tempdir = tempfile.tempdir
        self.home = tempfile.mkdtemp(prefix="hermes-concise-", dir=_TMP_BASE)
        os.environ["HERMES_HOME"] = self.home

    def tearDown(self):
        tempfile.tempdir = self._old_tempdir
        if self._old_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self._old_home
        shutil.rmtree(self.home, ignore_errors=True)

    def write_config(self, text):
        with open(os.path.join(self.home, "config.yaml"), "w", encoding="utf-8") as fh:
            fh.write(text)


def _stable_tier(platform):
    from agent.system_prompt import build_system_prompt_parts
    from run_agent import AIAgent

    agent = AIAgent(api_key="test-key", base_url="http://127.0.0.1:9/v1", provider="custom",
                    model="test/model", platform=platform, quiet_mode=True,
                    skip_context_files=True, skip_memory=True)
    return build_system_prompt_parts(agent)["stable"]


def _blocks():
    from agent.prompt_builder import OUTPUT_EFFICIENCY_GUIDANCE, TONE_AND_STYLE_GUIDANCE
    return TONE_AND_STYLE_GUIDANCE, OUTPUT_EFFICIENCY_GUIDANCE


class PromptTest(TempHome):
    def test_default_prompt_has_no_blocks_and_equals_stripped_on_prompt(self):
        tone, eff = _blocks()
        for platform in ("cli", "telegram"):
            self.write_config("")
            default = _stable_tier(platform)
            self.assertNotIn(tone, default)
            self.assertNotIn(eff, default)
            self.write_config("agent:\n  concise_output_guidance: true\n")
            on = _stable_tier(platform)
            self.assertEqual(on.replace(tone + "\n\n" + eff + "\n\n", ""), default)

    def test_on_cli_has_both_blocks_after_identity(self):
        tone, eff = _blocks()
        self.write_config("agent:\n  concise_output_guidance: true\n")
        prompt = _stable_tier("cli")
        self.assertIn(tone + "\n\n" + eff, prompt)
        from agent.prompt_builder import DEFAULT_AGENT_IDENTITY
        self.assertTrue(prompt.startswith(DEFAULT_AGENT_IDENTITY + "\n\n" + tone))

    def test_on_messaging_and_cron_have_no_blocks(self):
        tone, eff = _blocks()
        self.write_config("agent:\n  concise_output_guidance: true\n")
        for platform in ("telegram", "slack", "cron"):
            prompt = _stable_tier(platform)
            self.assertNotIn(tone, prompt, platform)
            self.assertNotIn(eff, prompt, platform)


def _status_text(display_cfg, total, last):
    import cli as cli_mod
    from cli import HermesCLI

    old = cli_mod.CLI_CONFIG.get("display")
    cli_mod.CLI_CONFIG["display"] = {**(old or {}), **display_cfg}
    try:
        obj = HermesCLI.__new__(HermesCLI)
        obj.model = "anthropic/claude-sonnet-4-20250514"
        obj.session_start = datetime.now() - timedelta(minutes=14)
        obj.conversation_history = [{"role": "user", "content": "hi"}]
        obj.agent = SimpleNamespace(
            model=obj.model, provider="anthropic", base_url="",
            session_input_tokens=1000, session_output_tokens=100, session_cache_read_tokens=0,
            session_cache_write_tokens=0, session_prompt_tokens=1000, session_completion_tokens=100,
            session_total_tokens=1100, session_api_calls=2, get_rate_limit_state=lambda: None,
            context_compressor=SimpleNamespace(last_prompt_tokens=1000, context_length=200000,
                                               compression_count=0))
        obj._status_bar_visible = True
        obj._inference_timer = bool(cli_mod.CLI_CONFIG["display"].get("inference_timer", False))
        obj._inference_total_seconds = total
        obj._last_inference_seconds = last
        return obj._build_status_bar_text(width=140)
    finally:
        cli_mod.CLI_CONFIG["display"] = old


class TimerTest(TempHome):
    def test_timer_on_shows_total_and_last(self):
        text = _status_text({"inference_timer": True}, 125.0, 7.0)
        self.assertIn("∑ 2m", text)
        self.assertIn("↩ 7s", text)

    def test_timer_off_shows_nothing(self):
        text = _status_text({"inference_timer": False}, 125.0, 7.0)
        self.assertNotIn("∑", text)
        self.assertNotIn("↩", text)

    def test_default_config_key_is_off(self):
        from hermes_cli.config_defaults import DEFAULT_CONFIG
        self.assertIs(DEFAULT_CONFIG["display"]["inference_timer"], False)
        self.assertIs(DEFAULT_CONFIG["agent"]["concise_output_guidance"], False)


if __name__ == "__main__":
    unittest.main()
