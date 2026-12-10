# type: ignore  # fork test: real local terminal backend, temp HERMES_HOME, fake secrets only
"""Tests of the secure input broker port (fork finding e4ec511633c4, reduced: backend only, local backend only).

``security.secure_input.enabled`` (default off) adds ``request_secure_input`` and the terminal parameters
``stdin_secret_ref`` / ``env_secret_refs``. The value never enters the tool result, an error text, the log,
``.env`` or the shell snapshot; a ref is single use, bound to its session and ends with its TTL.
"""
import json
import logging
import os
import time

import pytest

from agent import secure_input_broker as broker
from agent.redact import redact_sensitive_text

FAKE = "fake-secure-value-7f3a9c1d"
SESSION = "session-A"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("TERMINAL_ENV", "local")
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path))
    broker.clear_all()
    yield tmp_path
    broker.clear_all()


@pytest.fixture()
def enabled(monkeypatch):
    monkeypatch.setattr(broker, "secure_input_enabled", lambda config=None: True)
    import tools.secure_input_tool as tool
    import tools.terminal_secure_input as glue
    for module in (glue, tool):
        monkeypatch.setattr(module, "secure_input_enabled", lambda config=None: True)


def _ref(value=FAKE, session=SESSION, ttl=600):
    return broker.register_secret(value, purpose="t", session_key=session, ttl_seconds=ttl)["secret_ref"]


def _terminal(command, session=SESSION, **kw):
    from approval.context import reset_current_session_key, set_current_session_key
    from tools.terminal_tool import terminal_tool
    token = set_current_session_key(session)
    try:
        return terminal_tool(command=command, task_id="secure-input-test", **kw)
    finally:
        reset_current_session_key(token)


def test_default_is_off_no_tool_no_schema_no_prompt_text(home):
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    from tools.registry import discover_builtin_tools, registry
    from tools.terminal_tool import _secure_input_schema_overrides
    assert DEFAULT_CONFIG["security"]["secure_input"] == {"enabled": False}
    assert _secure_input_schema_overrides() is None
    assert not broker.secure_input_enabled({"security": {"secure_input": {"enabled": "true"}}})
    discover_builtin_tools()
    assert registry.get_definitions({"request_secure_input"}, quiet=True) == []
    out = json.loads(_terminal("echo hi", stdin_secret_ref=_ref()))
    assert out["status"] == "blocked" and "disabled" in out["error"] and FAKE not in json.dumps(out)


def test_enabled_adds_schema_and_tool_with_callback(home, enabled):
    from tools import secure_input_tool as tool
    from tools.terminal_tool import _secure_input_schema_overrides
    props = _secure_input_schema_overrides()["parameters"]["properties"]
    assert {"stdin_secret_ref", "env_secret_refs"} <= set(props)
    seen = {}
    tool.set_secure_input_callback(lambda purpose, title, meta: seen.update(meta=meta) or FAKE)
    try:
        assert tool.check_secure_input_requirements()
        from approval.context import reset_current_session_key, set_current_session_key
        token = set_current_session_key(SESSION)
        try:
            result = tool.request_secure_input(purpose="npm_token")
        finally:
            reset_current_session_key(token)
    finally:
        tool.set_secure_input_callback(None)
    assert seen["meta"]["mode"] == "session_ref"
    assert FAKE not in result and json.loads(result)["secret_ref"].startswith("secret://session/")
    assert not tool.check_secure_input_requirements()


def test_stdin_and_env_secret_reach_the_command_but_not_any_sink(home, enabled, caplog):
    caplog.set_level(logging.DEBUG)
    stdin_ref, env_ref = _ref(FAKE), _ref(FAKE + "-env")
    result = _terminal('printf "[%s]" "$MY_TOKEN"; wc -c', stdin_secret_ref=stdin_ref,
                       env_secret_refs={"MY_TOKEN": env_ref})
    body = json.loads(result)
    assert body["exit_code"] == 0
    assert str(len(FAKE)) in body["output"]
    assert FAKE not in result and "[REDACTED SECURE INPUT]" in body["output"]
    after = json.loads(_terminal("printf '[%s]' \"${MY_TOKEN-unset}\""))
    assert "[unset]" in after["output"]
    assert FAKE not in caplog.text
    for path in home.rglob("*"):
        if path.is_file():
            assert FAKE.encode() not in path.read_bytes(), path
            assert (FAKE + "-env").encode() not in path.read_bytes(), path


def test_ref_is_single_use_and_checks_run_before_it_is_spent(home, enabled):
    ref = _ref()
    for bad in ({"command": "echo x", "background": True}, {"command": "echo x", "workdir": "/nonexistent-dir-xyz"}):
        out = json.loads(_terminal(bad.pop("command"), stdin_secret_ref=ref, **bad))
        assert out["status"] == "blocked" or out["exit_code"] != 0
    assert json.loads(_terminal("cat >/dev/null", stdin_secret_ref=ref))["exit_code"] == 0
    again = json.loads(_terminal("cat", stdin_secret_ref=ref))
    assert again["status"] == "blocked" and "already been consumed" in again["error"] and FAKE not in json.dumps(again)


def test_ref_is_bound_to_its_session_and_a_bad_ref_burns_no_good_one(home, enabled):
    ref = _ref(session="session-A")
    other = json.loads(_terminal("cat", session="session-B", stdin_secret_ref=ref))
    assert other["status"] == "blocked" and "another session" in other["error"]
    good, bad = _ref(), "secret://session/does-not-exist"
    mixed = json.loads(_terminal("cat", stdin_secret_ref=good, env_secret_refs={"X": bad}))
    assert mixed["status"] == "blocked"
    assert json.loads(_terminal("cat >/dev/null", stdin_secret_ref=good))["exit_code"] == 0
    assert json.loads(_terminal("cat >/dev/null", stdin_secret_ref=ref))["exit_code"] == 0  # B's refusal spent nothing


def test_reserved_env_names_and_non_local_backends_are_refused(home, enabled, monkeypatch):
    for name in ("PATH", "LD_PRELOAD", "HERMES_HOME", "1BAD", "a-b"):
        out = json.loads(_terminal("env", env_secret_refs={name: _ref()}))
        assert out["status"] == "blocked" and "not allowed" in out["error"]
    from tools.terminal_secure_input import refusal
    assert "local terminal backend" in refusal(_ref(), None, background=False, env_type="docker")


def test_redaction_outlives_the_ref_until_the_ttl_ends(home, monkeypatch):
    ref = _ref(ttl=600)
    broker.consume_secrets([ref], consumer="terminal", session_key=SESSION)
    assert FAKE not in redact_sensitive_text(f"echoed {FAKE} back", force=True)
    assert FAKE not in broker.redact_secure_input_values(f"a{FAKE}b")
    now = time.time()
    monkeypatch.setattr(broker.time, "time", lambda: now + 601)
    assert broker.redact_secure_input_values(f"echoed {FAKE}") == f"echoed {FAKE}"
    with pytest.raises(broker.SecretBrokerError):
        broker.consume_secrets([ref], consumer="terminal", session_key=SESSION)


def test_ttl_is_clamped_and_empty_value_is_refused(home):
    assert broker.register_secret(FAKE, purpose="t", session_key="s", ttl_seconds=10**9)["ttl_seconds"] == 3600
    with pytest.raises(broker.SecretBrokerError):
        broker.register_secret("", purpose="t", session_key="s")
