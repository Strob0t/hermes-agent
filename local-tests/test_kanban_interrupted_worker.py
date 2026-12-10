"""A worker killed by SIGTERM/SIGINT is requeued without a failure; other signals still crash."""
import signal

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(kb, "_pid_alive", lambda _pid: False)
    monkeypatch.setenv("HERMES_KANBAN_CRASH_GRACE_SECONDS", "0")
    kb._INITIALIZED_PATHS.clear()
    kb.init_db()
    return home


def _kill_and_sweep(conn, tid, pid, sig):
    host = kb._claimer_id().split(":", 1)[0]
    kb.claim_task(conn, tid, claimer=f"{host}:w{pid}")
    conn.execute("UPDATE tasks SET worker_pid=? WHERE id=?", (pid, tid))
    conn.commit()
    kbd._record_worker_exit(pid, int(sig))
    return kbd.detect_crashed_workers(conn)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_graceful_signal_requeues_without_failure(kanban_home, sig):
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="restart", assignee="a")
        for i in range(5):
            crashed = _kill_and_sweep(conn, tid, 71000 + i, sig)
            assert tid not in crashed
            assert tid in kbd.detect_crashed_workers._last_interrupted  # ty: ignore[missing-attribute]
            task = kb.get_task(conn, tid)
            assert task is not None
            assert task.status == "ready"
            assert task.consecutive_failures == 0
        run = kb.latest_run(conn, tid)
        assert run is not None
        assert run.outcome == "interrupted"


def test_sigkill_still_counts_as_crash(kanban_home):
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="oom", assignee="a")
        crashed = _kill_and_sweep(conn, tid, 72000, signal.SIGKILL)
        assert tid in crashed
        task = kb.get_task(conn, tid)
        run = kb.latest_run(conn, tid)
        assert task is not None and run is not None
        assert task.consecutive_failures == 1
        assert run.outcome == "crashed"
