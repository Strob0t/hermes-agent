"""REST transcript reads follow a local chat's receipt segment after an auto-reset.

An auto-reset child (``model_config._reset_from``) is skipped by ``resolve_resume_target``, so
``/messages`` and ``/timeline`` served the old segment while the gateway resume served the new one.
"""
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from persistence.conversation.lineage import CompressionChild
from persistence.conversation.messages import NewMessage
from persistence_assembly import open_persistence, profile_scope
from tests.fixtures.storage_seed import seed_messages, seed_session

LOGICAL = "local-test"
RESET = "20261128_122508_f52c861c"


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


def _say(text, role="user"):
    return {"role": role, "content": text}


def _seed_reset_chat(home):
    with open_persistence(profile_scope(home=home)) as store:
        seed_session(store, LOGICAL, "desktop", end_reason="session_reset")
        seed_messages(store, LOGICAL, _say("old question"), _say("old answer", "assistant"))
        seed_session(store, RESET, "desktop", parent_session_id=LOGICAL,
                     model_config={"_reset_from": LOGICAL})
        seed_messages(store, RESET, _say("new question"), _say("new answer", "assistant"))
    with sqlite3.connect(home / "state.db") as db:
        db.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)",
                   (f"gateway.local_policy.v1:{LOGICAL}", json.dumps({"entry": {"session_id": RESET}})))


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
        return _timeline_session_id(store, sid, "default")


def test_reset_chat_reads_the_receipt_segment(home):
    _seed_reset_chat(home)
    with _client() as client:
        assert _read(client, LOGICAL) == (RESET, ["new question", "new answer"])
        assert client.get(f"/api/sessions/{LOGICAL}/timeline").json()["session_id"] == RESET
    assert _timeline_sid(home, LOGICAL) == RESET


def test_plain_session_reads_its_own_rows(home):
    with open_persistence(profile_scope(home=home)) as store:
        seed_session(store, "plain", "desktop")
        seed_messages(store, "plain", _say("hi"), _say("hello", "assistant"))
    with _client() as client:
        assert _read(client, "plain") == ("plain", ["hi", "hello"])
    assert _timeline_sid(home, "plain") == "plain"


def test_compression_chain_reads_its_tip(home):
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
