# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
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
import os
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from gateway.config import PlatformConfig
from gateway.platforms.webhook import WebhookAdapter
from gateway.session_envelope import restore_native
from _settle_writers import wait_for_status_writer
from _webhook_route_authority import mount_authority

CONT_PROMPT = "Still open: item 2. Continue with it."


def _manager(*, should_continue: bool = True) -> MagicMock:
    mgr = MagicMock()
    mgr.is_active.return_value = should_continue
    mgr.evaluate_after_turn.return_value = {
        "should_continue": should_continue, "continuation_prompt": CONT_PROMPT if should_continue else "",
        "message": "", "status": "active" if should_continue else "done"}
    # GoalManager API of upstream v1.0.3: a MagicMock attribute is truthy, so name the values.
    mgr.judges_after_turn.return_value = True
    mgr.superseded = False
    mgr.unless_replaced.return_value.__enter__.return_value = None
    mgr.unless_replaced.return_value.__exit__.return_value = False
    return mgr


class WebhookContinuationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(wait_for_status_writer)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)

        adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={
            "secret": "owned-secret", "routes": {"fixture": {"prompt": "{text}", "deliver": "log"}}}))
        app = web.Application()
        mount_authority(app, adapter)
        app.router.add_post("/webhooks/{route_name}", adapter._handle_webhook)
        client = TestClient(TestServer(app))
        await client.__aenter__()
        self.addAsyncCleanup(client.__aexit__, None, None, None)

        body = json.dumps({"text": "set the goal"}).encode()
        headers = {"X-GitHub-Delivery": "goal-delivery-1", "X-Hub-Signature-256": "sha256=" + hmac.new(
            b"owned-secret", body, hashlib.sha256).hexdigest()}
        response = await client.post("/webhooks/fixture", data=body, headers=headers)
        self.assertEqual(response.status, 202, await response.text())
        for task in list(adapter._background_tasks):
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        runner = adapter._message_handler.__self__
        authority = runner.session_authority
        sid = next(iter(authority.sessions))
        first = authority.persistence.admissions.list(session_id=sid, pending_only=False)[0]
        self.hook = SimpleNamespace(adapter=adapter, runner=runner, authority=authority, sid=sid,
                                    first=first, source=restore_native(dict(first.payload), runner).source)

    def _rows(self):
        return self.hook.authority.persistence.admissions.list(session_id=self.hook.sid, pending_only=False)

    def _settle_head(self):
        hook = self.hook
        store = hook.authority.persistence.admissions
        claimed = store.claim(epoch=hook.authority.epoch, session_id=hook.sid)
        store.settle(epoch=hook.authority.epoch, admission_id=claimed.admission_id,
                     generation=claimed.generation, outcome="completed")

    async def _goal_turn(self, mgr):
        hook = self.hook

        async def manager(*_args):
            return mgr

        hook.runner._post_turn_manager = manager
        entry = hook.runner.session_store.lookup_by_session_key(hook.runner._session_key_for_source(hook.source))
        await hook.runner._post_turn_goal_continuation(
            session_entry=SimpleNamespace(session_id=entry.session_id), source=hook.source,
            final_response="I wrote the intro.", agent_result={"messages": []})

    def _finalizer(self):
        hook = self.hook
        receipt = hook.authority._receipt(dataclasses.asdict(
            hook.authority.persistence.admissions.get(admission_id=hook.first.admission_id)))
        return asyncio.create_task(hook.adapter._finalize_delivery(
            SimpleNamespace(source=hook.source), hook.authority, receipt))

    async def test_continuing_goal_admits_one_continuation_in_the_same_session(self):
        self._settle_head()
        await self._goal_turn(_manager())

        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1].payload["text"], CONT_PROMPT)
        self.assertEqual(
            rows[1].payload["native_text_v1"]["source"]["chat_id"],
            self.hook.first.payload["native_text_v1"]["source"]["chat_id"])

    async def test_no_active_goal_admits_nothing_and_the_session_is_finalized(self):
        self._settle_head()
        await self._goal_turn(_manager(should_continue=False))

        self.assertEqual(len(self._rows()), 1)
        await asyncio.wait_for(self._finalizer(), 5)
        self.assertEqual(
            self.hook.authority.persistence.sessions.get(self.hook.sid).end_reason, "webhook_complete")

    async def test_session_is_finalized_only_after_the_continuation_settles(self):
        hook = self.hook
        self._settle_head()
        await self._goal_turn(_manager())
        finalizer = self._finalizer()
        await asyncio.sleep(0.2)

        self.assertFalse(finalizer.done())
        self.assertIsNone(hook.authority.persistence.sessions.get(hook.sid).ended_at)

        self._settle_head()
        for waiter in list(hook.authority.waiters.values()):
            if not waiter.done():
                waiter.set_result(None)
        await asyncio.wait_for(finalizer, 5)
        self.assertEqual(hook.authority.persistence.sessions.get(hook.sid).end_reason, "webhook_complete")


if __name__ == "__main__":
    unittest.main()
