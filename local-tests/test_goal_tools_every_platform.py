# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""``goals.agent_tools`` offers the goal tools to the model of every goal loop caller's platform.

Toolset ``goals`` is in no platform default (``test_goal_tools`` pins that), so before this the key
alone was not enough: the model only got the tools if the user ALSO added ``goals`` to
``platform_toolsets.<platform>`` by hand. Every caller whose loop the tools are for — the CLI and
the webapp (platform key ``cli``), a gateway platform such as telegram, and the api_server inline
loop — therefore ran with a goal loop whose model could not touch its own items.

``_get_platform_tools`` is the single place every one of those callers resolves its toolsets
through, so the key is folded in there. The opt-in path only: with the key off nothing changes, an
explicitly saved EMPTY list still means no toolsets, and ``agent.disabled_toolsets`` still wins.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The platform key each of the 4 goal loop callers resolves its toolsets under. The CLI and the
# webapp share ``cli`` (tui_gateway/agent_factory.py), the gateway hook uses the chat platform.
CALLER_PLATFORMS = ("cli", "telegram", "api_server")
GOAL_TOOLS = ("goal_set", "goal_claim")


def _config(**goal_keys) -> dict:
    return {"goals": goal_keys}


def _resolved_tools(config: dict, platform: str) -> set[str]:
    """The TOOL names a platform's model is offered, through the real resolution path."""
    from hermes_cli.tools_config import _get_platform_tools
    from tools.toolsets import resolve_toolset

    names: set[str] = set()
    for toolset in _get_platform_tools(config, platform):
        names |= set(resolve_toolset(toolset))
    return names


class _HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)


class TestEveryCallerPlatform(_HomeCase):
    def _check_the_key_on_offers_the_goal_tools(self, platform):
        resolved = _resolved_tools(_config(agent_tools=True, multi=True), platform)

        self.assertLessEqual(set(GOAL_TOOLS), resolved, platform)

    def test_the_key_on_offers_the_goal_tools_0(self):
        self._check_the_key_on_offers_the_goal_tools(CALLER_PLATFORMS[0])

    def test_the_key_on_offers_the_goal_tools_1(self):
        self._check_the_key_on_offers_the_goal_tools(CALLER_PLATFORMS[1])

    def test_the_key_on_offers_the_goal_tools_2(self):
        self._check_the_key_on_offers_the_goal_tools(CALLER_PLATFORMS[2])

    def _check_the_key_off_offers_none_of_them(self, platform):
        resolved = _resolved_tools(_config(agent_tools=False, multi=True), platform)

        self.assertFalse(set(GOAL_TOOLS) & resolved, platform)

    def test_the_key_off_offers_none_of_them_0(self):
        self._check_the_key_off_offers_none_of_them(CALLER_PLATFORMS[0])

    def test_the_key_off_offers_none_of_them_1(self):
        self._check_the_key_off_offers_none_of_them(CALLER_PLATFORMS[1])

    def test_the_key_off_offers_none_of_them_2(self):
        self._check_the_key_off_offers_none_of_them(CALLER_PLATFORMS[2])

    def _check_no_goals_key_at_all_offers_none_of_them(self, platform):
        resolved = _resolved_tools({}, platform)

        self.assertFalse(set(GOAL_TOOLS) & resolved, platform)

    def test_no_goals_key_at_all_offers_none_of_them_0(self):
        self._check_no_goals_key_at_all_offers_none_of_them(CALLER_PLATFORMS[0])

    def test_no_goals_key_at_all_offers_none_of_them_1(self):
        self._check_no_goals_key_at_all_offers_none_of_them(CALLER_PLATFORMS[1])

    def test_no_goals_key_at_all_offers_none_of_them_2(self):
        self._check_no_goals_key_at_all_offers_none_of_them(CALLER_PLATFORMS[2])

    def _check_the_toolset_itself_is_added(self, platform):
        from hermes_cli.tools_config import _get_platform_tools

        self.assertIn("goals", _get_platform_tools(_config(agent_tools=True), platform), platform)
        self.assertNotIn(
            "goals", _get_platform_tools(_config(agent_tools=False), platform), platform)

    def test_the_toolset_itself_is_added_0(self):
        self._check_the_toolset_itself_is_added(CALLER_PLATFORMS[0])

    def test_the_toolset_itself_is_added_1(self):
        self._check_the_toolset_itself_is_added(CALLER_PLATFORMS[1])

    def test_the_toolset_itself_is_added_2(self):
        self._check_the_toolset_itself_is_added(CALLER_PLATFORMS[2])


class TestItStaysOptIn(_HomeCase):
    def test_a_saved_platform_list_still_gets_them(self):
        """The key is the opt-in, so an explicit list the user saved earlier is not a block."""
        config = {**_config(agent_tools=True), "platform_toolsets": {"cli": ["hermes-cli"]}}

        self.assertLessEqual(set(GOAL_TOOLS), _resolved_tools(config, "cli"))

    def test_an_explicitly_empty_list_still_means_none(self):
        """An explicitly saved empty list is authoritative: zero toolsets stays zero."""
        from hermes_cli.tools_config import _get_platform_tools

        config = {**_config(agent_tools=True), "platform_toolsets": {"cli": []}}

        self.assertNotIn("goals", _get_platform_tools(config, "cli"))

    def test_disabled_toolsets_still_overrides_the_key(self):
        """``agent.disabled_toolsets`` is the global suppression list and runs last."""
        from hermes_cli.tools_config import _get_platform_tools

        config = {**_config(agent_tools=True), "agent": {"disabled_toolsets": ["goals"]}}

        self.assertNotIn("goals", _get_platform_tools(config, "cli"))

    def test_the_other_toolsets_of_a_platform_are_untouched(self):
        """Only ``goals`` is added: the platform's own default stays exactly as it was."""
        from hermes_cli.tools_config import _get_platform_tools

        off = _get_platform_tools(_config(agent_tools=False), "cli")
        on = _get_platform_tools(_config(agent_tools=True), "cli")

        self.assertEqual(on - off, {"goals"})
        self.assertEqual(off - on, set())

    def _check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it(self, value, expected):
        """Same truthiness as ``goals.agent_tools_enabled``, so the two can never disagree."""
        from hermes_cli.tools_config import _get_platform_tools

        present = "goals" in _get_platform_tools(_config(agent_tools=value), "cli")

        self.assertIs(present, expected)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_0(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it(True, True)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_1(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("true", True)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_2(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("yes", True)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_3(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("on", True)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_4(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("1", True)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_5(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it(False, False)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_6(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("false", False)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_7(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("no", False)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_8(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it(None, False)

    def test_the_key_is_read_as_a_bool_like_the_goal_code_reads_it_9(self):
        self._check_the_key_is_read_as_a_bool_like_the_goal_code_reads_it("", False)

    def test_a_garbage_goals_section_is_not_an_opt_in(self):
        from hermes_cli.tools_config import _get_platform_tools

        self.assertNotIn("goals", _get_platform_tools({"goals": "nonsense"}, "cli"))


class TestModelDefinitions(_HomeCase):
    def test_the_tools_reach_the_model_definitions_on_a_caller_platform(self):
        """End of the chain: the resolved toolsets really produce the tool definitions a model sees."""
        import tools.goal_tools
        from hermes_cli.tools_config import _get_platform_tools
        from tools import schemas
        from tools.registry import invalidate_check_fn_cache

        (self.home / "config.yaml").write_text(
            json.dumps(_config(agent_tools=True, multi=True)), encoding="utf-8")
        invalidate_check_fn_cache()
        toolsets = sorted(_get_platform_tools(_config(agent_tools=True, multi=True), "cli"))
        names = {td["function"]["name"] for td in schemas.get_tool_definitions(
            enabled_toolsets=toolsets, quiet_mode=True, skip_tool_search_assembly=True)}

        self.assertLessEqual(set(GOAL_TOOLS), names)


if __name__ == "__main__":
    unittest.main()
