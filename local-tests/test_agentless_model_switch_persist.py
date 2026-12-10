"""A TUI model switch with no live agent persists the route and the marker (finding 61c893a1c02d)."""
import os
import tempfile
from types import SimpleNamespace

import pytest

from persistence.conversation.messages import ConversationRequest
from persistence.conversation.sessions import NewSession
from persistence_assembly import open_persistence, profile_scope


# Copied from tests/fixtures/storage_read.py: the image does not ship the tests package.
def conversation(store, session_id, request=ConversationRequest()):
    return [message.as_openai_message() for message in store.messages.read_conversation(session_id, request)]


KEY = "local-" + ("a" * 64)

@pytest.fixture(autouse=True)
def _restore_environ():
    """Importing the gateway or TUI server bridges config into ``os.environ``; later tests must not see it."""
    saved, tempdir = dict(os.environ), tempfile.tempdir
    yield
    os.environ.clear()
    os.environ.update(saved)
    tempfile.tempdir = tempdir



def _switch(monkeypatch, db, session, raw):
    from tui_gateway import server

    result = SimpleNamespace(
        success=True, new_model="gemini-3.8-flash-high", target_provider="easycliproxyapi_ws",
        base_url="http://127.0.0.1:8318/v1", api_key="sk-test", api_mode="chat_completions",
        warning_message="", error_message="", model_info=None, runtime_capabilities=None)
    monkeypatch.setattr("hermes_cli.model_switch.switch_model", lambda **_kw: result)
    monkeypatch.setattr(server, "_get_db", lambda: db)
    monkeypatch.setattr(server, "_config_model_target", lambda: ("deepseek/deepseek-v4.1-flash", "cmdcode2api"))
    monkeypatch.setattr(server, "_is_routable_provider", lambda _provider: True)
    return server._apply_model_switch("sid", session, raw, confirm_expensive_model=True, persist_override=False)  # ty: ignore[missing-attribute]


def _db_with_session(tmp_path):
    db = open_persistence(profile_scope(home=tmp_path))
    db.sessions.create(NewSession(
        KEY, source="local", model="deepseek/deepseek-v4.1-flash",  # ty: ignore[invalid-argument-type]
        model_config={"model": "deepseek/deepseek-v4.1-flash", "provider": "cmdcode2api",
                      "gateway_runtime": {"provider": "cmdcode2api", "base_url": "http://127.0.0.1:11434/v1"}}))
    return db


def test_agentless_provider_pick_writes_marker_and_route(tmp_path, monkeypatch):
    db = _db_with_session(tmp_path)
    try:
        session = {"agent": None, "session_key": KEY,
                   "history": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]}
        out = _switch(monkeypatch, db, session, "gemini-3.8-flash-high --provider easycliproxyapi_ws")
        assert out["value"] == "gemini-3.8-flash-high"
        marker = session["history"][-1]
        assert marker["display_kind"] == "model_switch"
        assert "via provider easycliproxyapi_ws" in marker["content"]
        row = db.sessions.get(KEY)
        assert row.model == "gemini-3.8-flash-high"
        assert row.model_config["provider"] == "easycliproxyapi_ws"
        assert row.model_config["gateway_runtime"]["provider"] == "easycliproxyapi_ws"
        assert row.model_config["gateway_runtime"]["base_url"] == "http://127.0.0.1:8318/v1"
        assert "sk-test" not in str(row.model_config)
        stored = [r["content"] for r in conversation(db, KEY, ConversationRequest())]
        assert sum(c.startswith("[System: The active model for this chat has changed") for c in stored) == 1
    finally:
        db.close()


def test_agentless_once_does_not_persist(tmp_path, monkeypatch):
    db = _db_with_session(tmp_path)
    try:
        session = {"agent": None, "session_key": KEY, "history": []}
        with pytest.raises(ValueError, match="--once"):
            _switch(monkeypatch, db, session, "gemini-3.8-flash-high --provider easycliproxyapi_ws --once")
        assert db.sessions.get(KEY).model == "deepseek/deepseek-v4.1-flash"
        assert session["history"] == []
    finally:
        db.close()
