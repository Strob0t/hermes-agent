"""kanban.worker_token: a run's token gates worker transitions; default off changes nothing."""
import json
import sqlite3
from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd
from tools import kanban_tools as kt


@pytest.fixture
def board(monkeypatch, tmp_path):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_PROFILE", "test-worker")
    monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
    monkeypatch.delenv("HERMES_KANBAN_WORKER_TOKEN", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb._INITIALIZED_PATHS.clear()
    kb.init_db()
    return home


def _claim_as_worker(monkeypatch, enabled):
    monkeypatch.setattr(kb, "worker_token_enabled", lambda: enabled)
    monkeypatch.setattr(kt, "_attach_config_flag", lambda key: enabled if key == "worker_token" else False)
    conn = kbc.connect()
    try:
        tid = kb.create_task(conn, title="tok", assignee="test-worker")
        claimed = kb.claim_task(conn, tid)
        run_id = kb._current_run_id(conn, tid)
    finally:
        conn.close()
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(run_id))
    return tid, claimed


def _spawned_env(claimed, monkeypatch, tmp_path):
    captured = {}

    class _Proc:
        pid = 4242

    def fake_popen(cmd, **kw):
        captured.update(kw["env"])
        return _Proc()

    monkeypatch.setattr(kbd.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(kbd, "_open_worker_log", lambda *a, **k: open("/dev/null", "ab"))
    monkeypatch.setattr(kbd, "_worker_argv", lambda *a, **k: ["true"])
    monkeypatch.setattr(kbd, "_restart_safe_worker_argv", lambda t, c: c)
    import hermes_cli.kanban_worker_preflight as pre
    monkeypatch.setattr(pre, "refuse_unresolved_model", lambda *a, **k: None)
    kbd._default_spawn(claimed, str(tmp_path))
    return captured


def test_default_off_issues_no_token_and_accepts_the_worker(board, monkeypatch):
    tid, claimed = _claim_as_worker(monkeypatch, False)
    assert claimed.worker_token is None
    d = json.loads(kt._handle_complete({"task_id": tid, "summary": "done"}))
    assert d.get("ok") is True


def test_on_wrong_or_missing_token_is_refused_and_right_token_completes(board, monkeypatch, tmp_path):
    tid, claimed = _claim_as_worker(monkeypatch, True)
    assert claimed.worker_token
    env = _spawned_env(claimed, monkeypatch, tmp_path)
    assert env["HERMES_KANBAN_WORKER_TOKEN"] == claimed.worker_token
    with kbc.connect() as conn:
        stored = conn.execute("SELECT worker_token_hash FROM task_runs WHERE task_id=?", (tid,)).fetchone()[0]
    assert stored and stored != claimed.worker_token

    d = json.loads(kt._handle_complete({"task_id": tid, "summary": "x"}))
    assert "error" in d
    monkeypatch.setenv("HERMES_KANBAN_WORKER_TOKEN", "wrong")
    d = json.loads(kt._handle_complete({"task_id": tid, "summary": "x"}))
    assert "error" in d
    with kbc.connect() as conn:
        task = kb.get_task(conn, tid)
        assert task is not None and task.status == "running"

    monkeypatch.setenv("HERMES_KANBAN_WORKER_TOKEN", claimed.worker_token)
    d = json.loads(kt._handle_complete({"task_id": tid, "summary": "ok"}))
    assert d.get("ok") is True


def test_old_database_gets_the_token_column(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb._INITIALIZED_PATHS.clear()
    kb.init_db()
    db = kb.kanban_db_path()
    raw = sqlite3.connect(db)
    raw.execute("ALTER TABLE task_runs DROP COLUMN worker_token_hash")
    raw.commit()
    raw.close()
    kb._INITIALIZED_PATHS.clear()
    kb.init_db()
    with kbc.connect() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(task_runs)")}
    assert "worker_token_hash" in cols
