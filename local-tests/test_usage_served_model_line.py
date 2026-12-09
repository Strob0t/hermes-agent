# type: ignore  # fork test: mock agent, as tests/gateway/test_usage_command.py
"""Tests of the /usage served-model line (fork finding f56cd9023313, reduced), through the gateway command.

A routing proxy names the model that served the session in a response header (``agent.last_served_model``).
/usage then shows 1 line with that model and the context window of the compressor. Without a served model
(no header), /usage has no such line.
"""
import threading
from unittest.mock import MagicMock, patch

import pytest

SK = "agent:main:telegram:private:12345"


def _agent(served):
    agent = MagicMock()
    for key, value in {
        "model": "alias/fast", "provider": "custom", "base_url": None, "session_total_tokens": 50_000,
        "session_api_calls": 5, "session_prompt_tokens": 40_000, "session_completion_tokens": 10_000,
        "session_input_tokens": 35_000, "session_output_tokens": 10_000, "session_cache_read_tokens": 0,
        "session_cache_write_tokens": 0, "last_served_model": served,
    }.items():
        setattr(agent, key, value)
    ctx = MagicMock()
    ctx.last_prompt_tokens, ctx.context_length, ctx.compression_count = 30_000, 262_144, 0
    agent.context_compressor = ctx
    return agent


async def _usage(agent):
    from gateway.run import GatewayRunner

    runner = object.__new__(GatewayRunner)
    runner._running_agents = {}
    runner._agent_cache = {SK: (agent, "sig")}
    runner._agent_cache_lock = threading.Lock()
    runner.session_store = MagicMock()
    runner.session_store.persistence = None
    runner._session_key_for_source = MagicMock(return_value=SK)
    with patch("agent.rate_limit_tracker.format_rate_limit_compact", return_value="RPM: 50/60"):
        return await runner._handle_usage_command(MagicMock())


@pytest.mark.asyncio
async def test_usage_shows_served_model_and_window():
    result = await _usage(_agent("deploy/glm-5"))
    assert "Served model: `deploy/glm-5` (262,144 token window)" in result


@pytest.mark.asyncio
async def test_usage_has_no_line_without_served_model():
    assert "Served model" not in await _usage(_agent(None))
