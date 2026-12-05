"""goals.requeue_during_compress: a goal continuation that meets a manual /compress is queued.

On the TUI path the manual compress holds ``running`` (``_manual_compress_active``). Without the
key the post-turn follow-up sees ``running`` and returns, so the goal loop stops silently. With
the key the continuation lands in the session queue, which ``_manual_compress_turn`` drains on release.
"""

from __future__ import annotations

import json

import pytest

from hermes_cli import goals
from tui_gateway import prompt_turn

CONT = "[Continuing toward your standing goal]"


class _Lock:
    def __enter__(self):
        return True

    def __exit__(self, *exc):
        return False


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _run(monkeypatch, home, goal_keys, session):
    (home / "config.yaml").write_text(json.dumps({"goals": goal_keys}), encoding="utf-8")
    sent = []
    queued = []
    for name, value in {
        "_drain_queued_prompt": lambda *a, **k: False,
        "_session_turn_admission": lambda s: _Lock(),
        "_emit": lambda *a, **k: None,
        "_hook_failure": lambda *a, **k: None,
        "_run_prompt_submit": lambda rid, sid, sess, prompt: sent.append(prompt),
        "_enqueue_prompt": lambda sess, text, transport: queued.append(text),
    }.items():
        monkeypatch.setattr(prompt_turn, name, value, raising=False)
    prompt_turn._run_post_turn_followups(None, "s1", session, {}, CONT)
    return sent, queued


def _compressing_session():
    return {"session_key": "k", "running": True, "_manual_compress_active": True, "transport": None}


def test_default_drops_the_continuation_during_compress(monkeypatch, home):
    sent, queued = _run(monkeypatch, home, {}, _compressing_session())

    assert sent == [] and queued == []


def test_opt_in_queues_the_continuation_during_compress(monkeypatch, home):
    sent, queued = _run(monkeypatch, home, {"requeue_during_compress": True}, _compressing_session())

    assert sent == [] and queued == [CONT]


def test_opt_in_does_not_queue_behind_a_normal_running_turn(monkeypatch, home):
    session = {"session_key": "k", "running": True, "transport": None}

    sent, queued = _run(monkeypatch, home, {"requeue_during_compress": True}, session)

    assert sent == [] and queued == []


def test_opt_in_idle_session_still_dispatches(monkeypatch, home):
    session = {"session_key": "k", "running": False, "transport": None}

    sent, queued = _run(monkeypatch, home, {"requeue_during_compress": True}, session)

    assert sent == [CONT] and queued == []
