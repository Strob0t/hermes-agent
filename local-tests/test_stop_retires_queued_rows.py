"""Stop retires the accept-time rows of the queued prompts it discards (finding 7e531e482230)."""
import os
import tempfile

import pytest
import types

from persistence.conversation.messages import ConversationRequest, HeldCoverage, NewMessage
from persistence_assembly import open_persistence, profile_scope


# Copied from tests/fixtures/storage_read.py: the image does not ship the tests package.
def conversation(store, session_id, request=ConversationRequest()):
    return [message.as_openai_message() for message in store.messages.read_conversation(session_id, request)]


# Copied from tests/fixtures/storage_seed.py: the image does not ship the tests package.
def seed_messages(store, session_id, *messages):
    return [store.messages.append(session_id, NewMessage.from_live(message)) for message in messages]


@pytest.fixture(autouse=True)
def _restore_environ():
    """Importing the gateway or TUI server bridges config into ``os.environ``; later tests must not see it."""
    saved, tempdir = dict(os.environ), tempfile.tempdir
    yield
    os.environ.clear()
    os.environ.update(saved)
    tempfile.tempdir = tempdir



def _busy_session(monkeypatch, db):
    from tui_gateway import server

    monkeypatch.setattr(server, "_get_db", lambda: db)
    monkeypatch.setattr(server, "_schedule_agent_build", lambda _sid: None)
    monkeypatch.setattr(server, "_schedule_session_cap_enforcement", lambda: None)
    monkeypatch.setattr(server, "_register_session_cwd", lambda _session: None)
    resp = server.handle_request(  # ty: ignore[missing-attribute]
        {"id": "c", "method": "session.create", "params": {"cols": 96, "source": "desktop"}})
    assert "result" in resp, resp
    sid, key = resp["result"]["session_id"], resp["result"]["stored_session_id"]
    session = server._sessions[sid]
    session["agent"] = types.SimpleNamespace(session_id=key)
    server._ensure_session_db_row(session)  # ty: ignore[missing-attribute]
    seed_messages(db, key, {"role": "user", "content": "turn A"}, {"role": "assistant", "content": "working on A"})
    with session["history_lock"]:
        session["running"] = True
        server._start_inflight_turn(session, "turn A")  # ty: ignore[missing-attribute]
    return sid, key, session


def _queue(sid, session, text):
    from tui_gateway import server

    resp = server._handle_busy_submit("r1", sid, session, text, "ws-1", queued=True, display_kind=None)  # ty: ignore[missing-attribute]
    assert resp["result"]["status"] == "queued"


def _active(db, key):
    return [str(r["content"]) for r in conversation(db, key, ConversationRequest(include_row_ids=True))]


def test_stop_retires_the_discarded_queued_row(monkeypatch, tmp_path):
    from tui_gateway import server

    db = open_persistence(profile_scope(home=tmp_path))
    sid, key, session = _busy_session(monkeypatch, db)
    try:
        _queue(sid, session, "QUEUED-A")
        assert "QUEUED-A" in _active(db, key)
        server._interrupt_session_turn(sid, session)  # ty: ignore[missing-attribute]
        assert session.get("queued_prompt") is None
        assert _active(db, key) == ["turn A", "working on A"]
    finally:
        server._sessions.pop(sid, None)
        db.close()


def test_stop_retires_every_envelope_including_a_merged_one(monkeypatch, tmp_path):
    from tui_gateway import server

    db = open_persistence(profile_scope(home=tmp_path))
    sid, key, session = _busy_session(monkeypatch, db)
    try:
        _queue(sid, session, "M1")
        _queue(sid, session, "M2")
        session["attached_images"] = [str(tmp_path / "x.png")]
        _queue(sid, session, "IMG")
        assert _active(db, key)[-2:] == ["M1\n\nM2", "IMG"]
        server._interrupt_session_turn(sid, session)  # ty: ignore[missing-attribute]
        assert _active(db, key) == ["turn A", "working on A"]
    finally:
        server._sessions.pop(sid, None)
        db.close()


def test_stop_after_a_compaction_retires_the_cloned_row(monkeypatch, tmp_path):
    from tui_gateway import server

    db = open_persistence(profile_scope(home=tmp_path))
    sid, key, session = _busy_session(monkeypatch, db)
    try:
        _queue(sid, session, "QUEUED-A")
        held = [r["_row_id"] for r in conversation(db, key, ConversationRequest(include_row_ids=True))
                if r["content"] != "QUEUED-A"]
        db.messages.compact(key, [NewMessage.from_live({"role": "user", "content": "[summary 1]"})],
                            coverage=HeldCoverage(covered_ids=tuple(held)))
        assert _active(db, key) == ["[summary 1]", "QUEUED-A"]
        server._interrupt_session_turn(sid, session)  # ty: ignore[missing-attribute]
        assert _active(db, key) == ["[summary 1]"]
    finally:
        server._sessions.pop(sid, None)
        db.close()
