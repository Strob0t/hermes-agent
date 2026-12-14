# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""K1B: the goal restart marker survives a drain-interrupted turn on the REAL return path.

The real ``_handle_message`` and the real ``_handle_message_with_agent`` run. Stubbed: the pre-agent
setup guard, ``_run_agent`` (returns the agent result dict) and the post-run stages. The last stage,
``_deliver_turn_response_then_limit_offer``, returns the delivered text (a str), as the real one does,
never the agent result dict. The full delivery path needs a session store and adapters: too heavy.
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

SID = "k1b-session"
KEY = "telegram:dm:123"
DRAIN = "interrupted_by_system(gateway_shutdown)"


class _Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        (home / "config.yaml").write_text(
            json.dumps({"goals": {"resume_on_start": True, "owner_gate": False}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        goals.GoalManager(session_id=SID, default_max_turns=100).set("write the report")


def _run(agent_result: dict):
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
    runner._run_agent = AsyncMock(return_value=agent_result)
    session_entry = SimpleNamespace(session_id=SID)
    prepared = SimpleNamespace(
        history=[], message_text="work", context_prompt="", title_user_message=None,
        persist_user_message=None, persist_user_timestamp=None, persist_user_display_kind=None,
        persistence_owner=None)
    setup = (source, session_entry, KEY, prepared, None, object(), (None, source))
    for name in ("_hmwa_stop_typing_for_turn", "_hmwa_post_turn_hooks", "_hmwa_persist_turn_transcript",
                 "_record_room_silence_decision"):
        setattr(runner, name, AsyncMock(return_value=None))
    runner._clear_session_env = lambda tokens: None
    runner._reply_anchor_for_event = lambda ev: None
    runner._is_session_run_current = lambda key, gen: True
    runner._hmwa_shape_agent_response = AsyncMock(return_value=("reply text", False, []))
    runner._usage_window_chat_wording = lambda res, resp: resp
    runner._hmwa_prepend_reasoning = lambda res, resp, src, silent: resp
    runner._hmwa_runtime_footer_line = lambda res, src, secs: ""
    runner._hmwa_classify_turn_failure = lambda res, hist, entry: (False, False, False)
    runner._hmwa_compression_exhaustion_reset = AsyncMock(return_value=("reply text", session_entry))
    runner._deliver_turn_response_then_limit_offer = AsyncMock(return_value="reply text")
    with patch("gateway.run_turn_setup_guard.run_preagent_setup", AsyncMock(return_value=(setup, None))), \
            patch("hermes_cli.observability.shared_metrics_gateway.start_reply_clock", MagicMock()), \
            patch("gateway.session_moa_turn.arm_admitted_moa", MagicMock()):
        returned = asyncio.run(runner._handle_message(event))
    return runner, returned


class TestK1bRestartMarkerReal(_Home):
    def test_drain_interrupted_turn_keeps_marker(self):
        _runner, returned = _run(
            {"interrupted": True, "turn_exit_reason": DRAIN, "final_response": "", "messages": []})

        assert returned == "reply text", "the real path returns the delivered text, not the dict"
        assert goal_restart.read_marker(SID) is not None

    def test_normal_turn_clears_marker(self):
        _run({"final_response": "done", "messages": []})

        assert goal_restart.read_marker(SID) is None

    def test_post_turn_hooks_get_the_agent_result_dict(self):
        result = {"final_response": "done", "messages": []}
        runner, _ = _run(result)

        assert runner._run_post_turn_hooks.await_args.kwargs["agent_result"] is result
