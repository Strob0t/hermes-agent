# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""REST transcript reads follow a local chat's receipt segment after an auto-reset.

An auto-reset child (``model_config._reset_from``) is skipped by ``resolve_resume_target``, so
``/messages`` and ``/timeline`` served the old segment while the gateway resume served the new one.
"""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from persistence.conversation.lineage import CompressionChild
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession
from persistence_assembly import open_persistence, profile_scope

LOGICAL = "local-test"
RESET = "20261128_122508_f52c861c"


# Copied from tests/fixtures/storage_seed.py: the image does not ship the tests package.
def seed_session(store, session_id, source, *, title=None, pinned=None, archived=None, hidden=None, end_reason=None,
                 origin_json=None, **fields):
    if origin_json is not None:
        fields["origin"] = json.loads(origin_json)
    store.sessions.create(NewSession(session_id=session_id, source=source, **fields))
    if title is not None:
        store.sessions.set_title(session_id, title)
    if pinned is not None:
        store.sessions.set_pinned(session_id, pinned)
    if archived is not None:
        store.sessions.set_archived(session_id, archived)
    if hidden is not None:
        store.sessions.set_hidden(session_id, hidden)
    if end_reason is not None:
        store.sessions.end(session_id, end_reason)
    return session_id


def seed_messages(store, session_id, *messages):
    return [store.messages.append(session_id, NewMessage.from_live(message)) for message in messages]


def _say(text, role="user"):
    return {"role": role, "content": text}


def _receipt():
    now = "2026-11-28T12:25:08+00:00"
    return {"profile_id": "default", "principal_id": "local", "request_id": "req-1", "session_id": LOGICAL,
            "route": "local", "legacy_session_id": LOGICAL, "lineage": [LOGICAL, RESET],
            "entry": {"session_id": RESET, "created_at": now, "updated_at": now, "origin": {"chat_id": "chat-1"}},
            "policy": {"source": "desktop", "model": None, "cwd": None, "request_json": ""}}


def _seed_reset_chat(home):
    with open_persistence(profile_scope(home=home)) as store:
        seed_session(store, LOGICAL, "desktop", end_reason="session_reset")
        seed_messages(store, LOGICAL, _say("old question"), _say("old answer", "assistant"))
        seed_session(store, RESET, "desktop", parent_session_id=LOGICAL,
                     model_config={"_reset_from": LOGICAL})
        seed_messages(store, RESET, _say("new question"), _say("new answer", "assistant"))
    with sqlite3.connect(home / "state.db") as db:
        db.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)",
                   (f"gateway.local_policy.v1:{LOGICAL}", json.dumps(_receipt())))
        legacy = {k: _receipt()[k] for k in ("session_id", "profile_id", "principal_id", "legacy_session_id")}
        db.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)",
                   (f"gateway.local_legacy.v1:{LOGICAL}", json.dumps(legacy)))


def _client():
    from hermes_cli.web_routers.sessions import manage_router
    app = FastAPI()
    app.include_router(manage_router)
    return TestClient(app)


def _read(client, sid):
    body = client.get(f"/api/sessions/{sid}/messages?order=oldest&limit=50").json()
    return body["session_id"], [m["content"] for m in body["messages"]]


def _timeline_sid(home, sid):
    from hermes_cli.web_routers.sessions import _timeline_session_id
    with open_persistence(profile_scope(home=home)) as store:
        return _timeline_session_id(store, sid, "default")[0]


class RestCurrentSegmentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        home_patch = mock.patch.object(Path, "home", return_value=Path(tmp.name))
        home_patch.start()
        self.addCleanup(home_patch.stop)
        env_patch = mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_reset_chat_reads_the_receipt_segment(self):
        home = self.home
        _seed_reset_chat(home)
        with _client() as client:
            assert _read(client, LOGICAL) == (LOGICAL, ["new question", "new answer"])
            assert client.get(f"/api/sessions/{LOGICAL}/timeline").json()["session_id"] == LOGICAL
        assert _timeline_sid(home, LOGICAL) == LOGICAL

    def test_plain_session_reads_its_own_rows(self):
        home = self.home
        with open_persistence(profile_scope(home=home)) as store:
            seed_session(store, "plain", "desktop")
            seed_messages(store, "plain", _say("hi"), _say("hello", "assistant"))
        with _client() as client:
            assert _read(client, "plain") == ("plain", ["hi", "hello"])
        assert _timeline_sid(home, "plain") == "plain"

    def test_compression_chain_reads_its_tip(self):
        home = self.home
        with open_persistence(profile_scope(home=home)) as store:
            seed_session(store, "chain", "desktop")
            seed_messages(store, "chain", _say("before"))
            store.lineage.publish_compression_child(
                "chain", CompressionChild(session_id="chain-tip", source="desktop"),
                [NewMessage(role="user", content="summary row")], require_compression_lease=False)
            seed_messages(store, "chain-tip", _say("after", "assistant"))
        with _client() as client:
            assert _read(client, "chain")[0] == "chain-tip"
        assert _timeline_sid(home, "chain") == "chain-tip"


if __name__ == "__main__":
    unittest.main()
