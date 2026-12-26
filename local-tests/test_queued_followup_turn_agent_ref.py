"""A queued follow-up hands the turn agent ref of a real ``TurnContext`` to the next ``_run_agent``."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from gateway.config import GatewayConfig, Platform
from gateway.run import GatewayRunner
from gateway.session import SessionSource
from gateway.turn_context import TurnContext


def _runner(run_agent: AsyncMock) -> GatewayRunner:
    runner = object.__new__(GatewayRunner)
    runner.config = GatewayConfig(group_sessions_per_user=False)
    runner.adapters = {}
    runner._MAX_INTERRUPT_DEPTH = 8
    runner._run_agent = run_agent
    runner._run_agent_deliver_first_response = AsyncMock()
    runner._is_goal_continuation_event = MagicMock(return_value=False)
    runner._session_key_for_source = MagicMock(return_value="agent:main:discord:dm:dm1")
    runner._prepare_profile_scoped_inbound_message_text = AsyncMock(return_value="the follow-up")
    runner._reply_anchor_for_event = MagicMock(return_value=None)
    runner._delivery_adapter_for = MagicMock(return_value=None)
    runner._refresh_agent_cache_message_count = AsyncMock()
    runner._is_session_run_current = MagicMock(return_value=True)
    return runner


@pytest.mark.asyncio
async def test_queued_followup_hands_turn_agent_ref_of_real_turn_context():
    run_agent = AsyncMock(return_value={"final_response": "done", "messages": []})
    runner = _runner(run_agent)
    source = SessionSource(platform=Platform.DISCORD, chat_id="dm1", chat_type="dm", user_id="u1", user_name="Owen")
    ref: list = [None]
    turn_ctx = TurnContext(
        source=source, session_id="sid", session_key="agent:main:discord:dm:dm1", run_generation=1,
        history=[], turn_agent_ref=ref,
    )
    pending_event = SimpleNamespace(
        source=source, message_id="6002", channel_prompt=None, message_type=None, internal=False, metadata={},
        reply_expected=None,
    )

    await GatewayRunner._run_agent_queued_followup(
        runner, turn_ctx, adapter=None, pending="hi again", pending_event=pending_event,
        response="resp", result={"interrupted": True, "messages": []}, stream_task=None,
    )

    call = run_agent.await_args
    assert call is not None
    assert call.kwargs["turn_agent_ref"] is ref
