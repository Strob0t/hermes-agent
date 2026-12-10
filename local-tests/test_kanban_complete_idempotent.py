"""kanban_complete on an already done task: success for the owning run, error for a stale run."""
import json

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from tools import kanban_tools as kt


@pytest.fixture
def worker(monkeypatch, tmp_path):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_PROFILE", "test-worker")
    monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
    kb._INITIALIZED_PATHS.clear()
    kb.init_db()
    conn = kbc.connect()
    try:
        tid = kb.create_task(conn, title="idem", assignee="test-worker")
        kb.claim_task(conn, tid)
        run_id = kb._current_run_id(conn, tid)
    finally:
        conn.close()
    monkeypatch.setenv("HERMES_KANBAN_TASK", tid)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(run_id))
    return tid, run_id


def _complete_first(tid, run_id):
    conn = kbc.connect()
    try:
        assert kb.complete_task(conn, tid, summary="first", expected_run_id=run_id)
    finally:
        conn.close()


def test_owning_run_recomplete_without_summary_succeeds(worker):
    tid, run_id = worker
    _complete_first(tid, run_id)
    d = json.loads(kt._handle_complete({"task_id": tid}))
    assert d.get("ok") is True
    assert d.get("already_complete") is True
    assert d.get("run_id") == run_id


def test_stale_run_recomplete_still_errors(worker, monkeypatch):
    tid, run_id = worker
    _complete_first(tid, run_id)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(run_id + 100))
    d = json.loads(kt._handle_complete({"task_id": tid}))
    assert "error" in d
    assert d.get("already_complete") is None
