"""The goals.owner_gate hook resolves the session in the claimed slot before setup. A stalled lookup
there ends at ``HERMES_AGENT_TIMEOUT`` like setup does, /stop ends it too, and no second lookup follows.
Real ``GatewayRunner._handle_message``; only the session lookup that hangs is replaced."""
import asyncio
import json

import pytest

from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.platforms.base import BasePlatformAdapter, SendResult
from gateway.platforms.event import MessageEvent
from gateway.run import GatewayRunner
from gateway.session import SessionSource


class _Adapter(BasePlatformAdapter):
    def __init__(self):
        super().__init__(PlatformConfig(enabled=True, token="x"), Platform.TELEGRAM)

    @property
    def name(self):
        return "telegram"

    async def connect(self, *, is_reconnect=False):
        return True

    async def disconnect(self):
        pass

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        return SendResult(success=True)

    async def get_chat_info(self, chat_id):
        return {"id": chat_id, "type": "private"}


def _runner(monkeypatch, home, *, gate: bool, timeout: str):
    (home / "config.yaml").write_text(json.dumps({"goals": {"owner_gate": gate}}), encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_AGENT_TIMEOUT", timeout)
    monkeypatch.setenv("TELEGRAM_ALLOWED_USERS", "42")
    runner = GatewayRunner(config=GatewayConfig())
    runner.adapters = {Platform.TELEGRAM: _Adapter()}
    return runner


def _stall(monkeypatch, runner):
    entered, lookups = asyncio.Event(), []

    async def resolve(source, **kwargs):
        lookups.append(source)
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(runner.async_session_store, "get_or_create_session", resolve)
    return entered, lookups


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", [False, True])
async def test_a_stalled_owner_hook_lookup_ends_at_the_setup_deadline(monkeypatch, tmp_path, gate):
    runner = _runner(monkeypatch, tmp_path, gate=gate, timeout="0.2")
    entered, lookups = _stall(monkeypatch, runner)
    source = SessionSource(platform=Platform.TELEGRAM, chat_id="42", chat_type="dm", user_id="42")
    reached = []

    async def hook(event):
        reached.append(event.text)
        await GatewayRunner._apply_owner_message_to_goal(runner, event)

    monkeypatch.setattr(runner, "_apply_owner_message_to_goal", hook)
    reply = await asyncio.wait_for(runner._handle_message(MessageEvent(text="hello", source=source)), 5)
    assert entered.is_set()
    assert reached == ["hello"]
    assert len(lookups) == 1
    assert reply and "Turn setup stalled" in reply
    assert not runner._is_session_running(runner._session_key_for_source(source))


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", [False, True])
async def test_stop_ends_a_stalled_owner_hook_lookup(monkeypatch, tmp_path, gate):
    runner = _runner(monkeypatch, tmp_path, gate=gate, timeout="600")
    entered, lookups = _stall(monkeypatch, runner)
    source = SessionSource(platform=Platform.TELEGRAM, chat_id="42", chat_type="dm", user_id="42")
    key = runner._session_key_for_source(source)
    task = asyncio.create_task(runner._handle_message(MessageEvent(text="hello", source=source)))
    await asyncio.wait_for(entered.wait(), 5)
    stop = runner._session_state(key).turn.setup_stop
    assert stop and stop()
    reply = await asyncio.wait_for(task, 5)
    assert reply is None
    assert len(lookups) == 1
    assert not runner._is_session_running(key)
