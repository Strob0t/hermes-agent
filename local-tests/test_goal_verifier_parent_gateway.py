# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""r13: a gateway platform turn hands its agent to the verifier judge as the child's parent.

``_run_post_turn_hooks`` runs after the turn released its running-agent slot
(``_run_agent_cleanup_turn_tasks`` is nested inside the awaited ``_handle_message_with_agent``), so
the registry lookup in ``_turn_agent_for_source`` is empty there. Without the handed-in
``turn_agent`` the verifier got ``parent_agent=None`` and, with ``verifier_fallback: none``, failed
closed on every webhook, telegram and other push platform turn.

The real ``_run_post_turn_hooks`` and ``_post_turn_goal_continuation`` run on a runner whose
running-agent slot is EMPTY; only ``GoalManager.evaluate_after_turn`` is spied.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from gateway.config import Platform
from gateway.run_goals import GatewayGoalsMixin
from hermes_cli.goals import manager as goals

SID = "goal-verifier-parent-gateway"
ANSWER = "I wrote the intro."


class _TurnAgent:
    enabled_toolsets = ("file", "terminal")


class _Runner(GatewayGoalsMixin):
    """The real post-turn hooks; every collaborator that needs a live gateway is a stub."""

    def __init__(self, mgr, running=None):
        self._mgr = mgr
        self._running = dict(running or {})
        self.notices = []

    async def _post_turn_manager(self, session_entry, label, module, load):
        return self._mgr

    @property
    def async_session_store(self):
        return SimpleNamespace(get_or_create_session=self._session)

    async def _session(self, source, touch_activity=True):
        return SimpleNamespace(session_id=SID)

    def _session_key_for_source(self, source):
        return "agent:main:" + str(source.platform.value)

    def _snapshot_running_agents(self):
        return dict(self._running)

    async def _run_in_executor_with_context(self, func, *args):
        return func(*args)

    async def _defer_goal_status_notice_after_delivery(self, source, msg, *, run_generation=None):
        self.notices.append(msg)

    async def _post_turn_loop_completion(self, **kw):
        return None

    async def _publish_local_control(self, source, only_if_present=False):
        return None


def _source(platform):
    return SimpleNamespace(platform=platform, chat_id="chat", thread_id=None)


def _spy_manager():
    mgr = MagicMock()
    mgr.is_active.return_value = True
    mgr.evaluate_after_turn.return_value = {
        "should_continue": False, "message": "", "continuation_prompt": "",
    }
    return mgr


def _hooks(runner, source, **kw):
    asyncio.run(runner._run_post_turn_hooks(
        agent_result={"final_response": ANSWER, "messages": []}, source=source, is_internal=False, **kw))


class VerifierParentGatewayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def _check_empty_running_slot_still_hands_the_turn_agent_to_the_verifier(self, platform):
        agent = _TurnAgent()
        mgr = _spy_manager()
        runner = _Runner(mgr, running={})

        _hooks(runner, _source(platform), turn_agent=agent)

        mgr.evaluate_after_turn.assert_called_once()
        self.assertIs(mgr.evaluate_after_turn.call_args.kwargs["parent_agent"], agent)

    def test_empty_running_slot_still_hands_the_turn_agent_to_the_verifier_0(self):
        self._check_empty_running_slot_still_hands_the_turn_agent_to_the_verifier(Platform.WEBHOOK)

    def test_empty_running_slot_still_hands_the_turn_agent_to_the_verifier_1(self):
        self._check_empty_running_slot_still_hands_the_turn_agent_to_the_verifier(Platform.TELEGRAM)

    def _check_the_handed_in_agent_wins_over_a_later_turns_registry_slot(self, platform):
        finished, later = _TurnAgent(), _TurnAgent()
        mgr = _spy_manager()
        runner = _Runner(mgr, running={"agent:main:" + platform.value: later})

        _hooks(runner, _source(platform), turn_agent=finished)

        self.assertIs(mgr.evaluate_after_turn.call_args.kwargs["parent_agent"], finished)

    def test_the_handed_in_agent_wins_over_a_later_turns_registry_slot_0(self):
        self._check_the_handed_in_agent_wins_over_a_later_turns_registry_slot(Platform.WEBHOOK)

    def test_the_handed_in_agent_wins_over_a_later_turns_registry_slot_1(self):
        self._check_the_handed_in_agent_wins_over_a_later_turns_registry_slot(Platform.TELEGRAM)

    def test_without_a_handed_in_agent_the_registry_lookup_stays_the_fallback(self):
        live = _TurnAgent()
        mgr = _spy_manager()
        runner = _Runner(mgr, running={"agent:main:webhook": live})

        _hooks(runner, _source(Platform.WEBHOOK))

        self.assertIs(mgr.evaluate_after_turn.call_args.kwargs["parent_agent"], live)

    def test_llm_mode_result_is_unchanged_with_a_handed_in_agent(self):
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"judge": {"mode": "llm"}}}), encoding="utf-8")
        from hermes_cli import goal_verifier

        real = goals.GoalManager(session_id=SID)
        real.set("write /tmp/report.txt")
        runner = _Runner(real)
        verdict = ("done", "the judge rated it done", False, None, False)

        with (patch.object(goals, "judge_goal", return_value=verdict) as judge,
              patch.object(goal_verifier, "run_verifier") as run_verifier):
            _hooks(runner, _source(Platform.WEBHOOK), turn_agent=_TurnAgent())

        judge.assert_called_once()
        run_verifier.assert_not_called()
        self.assertEqual(real.state.status, "done")


if __name__ == "__main__":
    unittest.main()
