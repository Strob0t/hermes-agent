# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""D1 (R5): a goal turn that the gateway drain interrupted keeps its restart marker.

The real ``GatewayRunner._handle_message`` runs around ``note_goal_turn_start`` / ``note_goal_turn_end``.
Only the admission helpers and the agent turn are stubbed.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from hermes_cli import goal_restart

from hermes_cli.goals import manager as goals

SID = "design-d1-session"
KEY = "telegram:dm:123"


class _Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"resume_on_start": True, "owner_gate": False}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        mgr = goals.GoalManager(session_id=SID, default_max_turns=100)
        mgr.set("write the report")


def _turn(draining: bool):
    from gateway.platforms.base import Platform
    from gateway.platforms.event import MessageEvent, MessageType
    from gateway.run import GatewayRunner
    from gateway.session import SessionSource

    source = SessionSource(platform=Platform.TELEGRAM, chat_id="123", chat_type="dm", user_id="1")
    event = MessageEvent(text="work", message_type=MessageType.TEXT, source=source, message_id="m1")
    runner = GatewayRunner.__new__(GatewayRunner)
    runner._draining = False
    runner._external_drain_active = False
    runner.session_store = SimpleNamespace(lookup_by_session_key=lambda key: SimpleNamespace(session_id=SID))
    runner._session_key_for_source = lambda src: KEY
    runner._session_state = lambda key: SimpleNamespace(turn=SimpleNamespace())
    runner._is_session_running = lambda key: False
    runner._claim_active_session_slot = lambda key, src: (None, None)
    runner._hm_rescue_orphaned_fifo = lambda ev, src, internal, key: (ev, src, internal)
    runner._persist_active_agents = lambda: None
    runner._begin_session_run_generation = lambda key: 1
    runner._is_session_run_current = lambda key, gen: gen == 1
    runner._restore_pending_one_turn_model_override = lambda key, gen: None
    runner._release_running_agent_state = lambda key, run_generation=None: None
    runner._release_turn_lease = lambda key, gen: None
    runner._hm_admit_event = AsyncMock(return_value=(event, source, True))
    runner._hm_estop_gate = lambda ev, src, internal: None
    runner._hm_pending_reply_intercepts = AsyncMock(return_value=None)
    runner._hm_authority_admission = AsyncMock(return_value=(False, None))
    runner._hm_evict_idle_stale_agent = lambda key: None
    runner._hm_dispatch_idle_commands = AsyncMock(return_value=(False, None))
    runner._hm_post_admission_consume = AsyncMock(return_value=(False, None))
    runner._run_post_turn_hooks = AsyncMock(return_value=None)
    runner._clear_durable_active_turn = AsyncMock(return_value=None)

    seen = {}

    async def _agent(ev, src, key, gen):
        seen["marker"] = goal_restart.read_marker(SID)
        if draining:
            runner._draining = True
            return {"interrupted": True, "turn_exit_reason": "interrupted_by_system(gateway_shutdown)"}
        return {"final_response": "done"}

    runner._handle_message_with_agent = _agent
    with patch("hermes_cli.observability.shared_metrics_gateway.start_reply_clock", MagicMock()), \
            patch("gateway.session_moa_turn.arm_admitted_moa", MagicMock()):
        asyncio.run(runner._handle_message(event))
    assert seen["marker"] is not None, "the turn must run under a marker"


class TestD1RestartMarker(_Home):
    def test_d1_drain_interrupted_turn_keeps_marker(self):
        """R5: a turn the drain interrupted must leave its goal:running marker for the restart resume."""
        _turn(draining=True)

        assert goal_restart.read_marker(SID) is not None, (
            "R5: a goal turn interrupted by the gateway drain lost its goal:running marker")

    def test_d1_green_normal_turn_clears_marker(self):
        """R5 companion: a turn that ends normally clears the marker."""
        _turn(draining=False)

        assert goal_restart.read_marker(SID) is None
