"""A goal that continues after a webhook turn runs its continuation in the same webhook session.

Real webhook adapter, real authority and real admission ledger; only the goal manager is a stub and
model execution is held (``authority._schedule`` is a no-op), as in the webhook route tests.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import json
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from gateway.config import PlatformConfig
from gateway.platforms.webhook import WebhookAdapter
from gateway.session_envelope import restore_native
from tests.gateway.fixtures.webhook_route_authority import mount_authority

CONT_PROMPT = "Still open: item 2. Continue with it."


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


def _manager(*, should_continue: bool = True) -> MagicMock:
    mgr = MagicMock()
    mgr.is_active.return_value = should_continue
    mgr.evaluate_after_turn.return_value = {
        "should_continue": should_continue, "continuation_prompt": CONT_PROMPT if should_continue else "",
        "message": "", "status": "active" if should_continue else "done"}
    return mgr


@pytest_asyncio.fixture
async def hook():
    adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={
        "secret": "owned-secret", "routes": {"fixture": {"prompt": "{text}", "deliver": "log"}}}))
    app = web.Application()
    mount_authority(app, adapter)
    app.router.add_post("/webhooks/{route_name}", adapter._handle_webhook)
    async with TestClient(TestServer(app)) as client:
        body = json.dumps({"text": "set the goal"}).encode()
        headers = {"X-GitHub-Delivery": "goal-delivery-1", "X-Hub-Signature-256": "sha256=" + hmac.new(
            b"owned-secret", body, hashlib.sha256).hexdigest()}
        response = await client.post("/webhooks/fixture", data=body, headers=headers)
        assert response.status == 202, await response.text()
        for task in list(adapter._background_tasks):
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        runner = adapter._message_handler.__self__
        authority = runner.session_authority
        sid = next(iter(authority.sessions))
        first = authority.persistence.admissions.list(session_id=sid, pending_only=False)[0]
        yield SimpleNamespace(adapter=adapter, runner=runner, authority=authority, sid=sid, first=first,
                              source=restore_native(dict(first.payload), runner).source)


def _rows(hook):
    return hook.authority.persistence.admissions.list(session_id=hook.sid, pending_only=False)


def _settle_head(hook):
    store = hook.authority.persistence.admissions
    claimed = store.claim(epoch=hook.authority.epoch, session_id=hook.sid)
    store.settle(epoch=hook.authority.epoch, admission_id=claimed.admission_id,
                 generation=claimed.generation, outcome="completed")


async def _goal_turn(hook, mgr):
    async def manager(*_args):
        return mgr

    hook.runner._post_turn_manager = manager
    entry = hook.runner.session_store.lookup_by_session_key(hook.runner._session_key_for_source(hook.source))
    await hook.runner._post_turn_goal_continuation(
        session_entry=SimpleNamespace(session_id=entry.session_id), source=hook.source,
        final_response="I wrote the intro.", agent_result={"messages": []})


def _finalizer(hook):
    receipt = hook.authority._receipt(dataclasses.asdict(
        hook.authority.persistence.admissions.get(admission_id=hook.first.admission_id)))
    return asyncio.create_task(hook.adapter._finalize_delivery(
        SimpleNamespace(source=hook.source), hook.authority, receipt))


@pytest.mark.asyncio
async def test_continuing_goal_admits_one_continuation_in_the_same_session(hook):
    _settle_head(hook)
    await _goal_turn(hook, _manager())

    rows = _rows(hook)
    assert len(rows) == 2
    assert rows[1].payload["text"] == CONT_PROMPT
    assert rows[1].payload["native_text_v1"]["source"]["chat_id"] == \
        hook.first.payload["native_text_v1"]["source"]["chat_id"]


@pytest.mark.asyncio
async def test_no_active_goal_admits_nothing_and_the_session_is_finalized(hook):
    _settle_head(hook)
    await _goal_turn(hook, _manager(should_continue=False))

    assert len(_rows(hook)) == 1
    await asyncio.wait_for(_finalizer(hook), 5)
    assert hook.authority.persistence.sessions.get(hook.sid).end_reason == "webhook_complete"


@pytest.mark.asyncio
async def test_session_is_finalized_only_after_the_continuation_settles(hook):
    _settle_head(hook)
    await _goal_turn(hook, _manager())
    finalizer = _finalizer(hook)
    await asyncio.sleep(0.2)

    assert not finalizer.done()
    assert hook.authority.persistence.sessions.get(hook.sid).ended_at is None

    _settle_head(hook)
    for waiter in list(hook.authority.waiters.values()):
        if not waiter.done():
            waiter.set_result(None)
    await asyncio.wait_for(finalizer, 5)
    assert hook.authority.persistence.sessions.get(hook.sid).end_reason == "webhook_complete"
