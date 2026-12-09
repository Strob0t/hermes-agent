"""Tests of the local kanban shared-write-lock patch (opt-in ``kanban.shared_write_lock``).

The patch adds ``_common_write_lock`` around every ``write_txn``. It takes the board's blocking
``<db>.dispatch.lock`` (the lock the dispatcher tick uses) and tracks held boards in the
thread-local ``_WRITE_LOCK_LOCAL``. The tests show:
 - with the default config (key off) a write opens no lock file;
 - with the key on, 2 processes that write at the same time are serialized and no row is lost;
 - with the key on, a writer waits while another process holds the board lock;
 - a write inside ``_dispatch_tick_lock`` (same thread) does not deadlock;
 - the lock is released after an exception in the write block.
Each test uses its own temp HERMES_HOME; nothing is written to ``~/.hermes/``.
"""
import fcntl
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

from hermes_cli import kanban_db as kb
import hermes_cli.kanban_db_connect as kc

HELPER = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from hermes_cli import kanban_db as kb
    import hermes_cli.kanban_db_connect as kc
    db, tag, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    conn = kc.connect(db_path=db)
    for i in range(n):
        kb.create_task(conn, title=f"{tag}-{i}")
    conn.close()
    """
)


class SharedWriteLockTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.db = self.home / "kanban.db"
        self.lock_file = self.home / "kanban.db.dispatch.lock"
        self._env = {k: os.environ.get(k) for k in ("HERMES_HOME", "HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD")}
        os.environ["HERMES_HOME"] = str(self.home)
        os.environ.pop("HERMES_KANBAN_DB", None)
        os.environ.pop("HERMES_KANBAN_BOARD", None)
        self.addCleanup(self._restore)
        kb.init_db(self.db)

    def _restore(self):
        kc._SHARED_WRITE_LOCK = None
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _enable(self, on=True):
        kc._SHARED_WRITE_LOCK = on

    def _child_env(self):
        (self.home / "config.yaml").write_text("kanban:\n  shared_write_lock: true\n")
        env = dict(os.environ)
        env["HERMES_HOME"] = str(self.home)
        env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
        return env

    def _count(self):
        conn = kc.connect(db_path=self.db)
        try:
            return conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        finally:
            conn.close()

    def test_default_off_opens_no_lock_file(self):
        self._enable(None)
        conn = kc.connect(db_path=self.db)
        try:
            kb.create_task(conn, title="x")
        finally:
            conn.close()
        self.assertFalse(self.lock_file.exists())

    def test_on_creates_lock_file(self):
        self._enable(True)
        conn = kc.connect(db_path=self.db)
        try:
            kb.create_task(conn, title="x")
        finally:
            conn.close()
        self.assertTrue(self.lock_file.exists())

    def test_two_processes_no_lost_row(self):
        env = self._child_env()
        n = 25
        procs = [
            subprocess.Popen([sys.executable, "-c", HELPER, str(self.db), tag, str(n)], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            for tag in ("a", "b")
        ]
        for p in procs:
            out, _ = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, out.decode(errors="replace"))
        self.assertEqual(self._count(), 2 * n)

    def test_writer_waits_while_other_process_holds_lock(self):
        env = self._child_env()
        self._enable(True)
        conn = kc.connect(db_path=self.db)
        try:
            with kb.write_txn(conn):
                p = subprocess.Popen([sys.executable, "-c", HELPER, str(self.db), "w", "1"], env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                time.sleep(2.0)
                self.assertIsNone(p.poll(), "writer finished while the lock was held")
            out, _ = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, out.decode(errors="replace"))
        finally:
            conn.close()
        self.assertEqual(self._count(), 1)

    def test_write_inside_dispatch_tick_does_not_deadlock(self):
        self._enable(True)
        result = {}

        def work():
            conn = kc.connect(db_path=self.db)
            try:
                with kc._dispatch_tick_lock(self.db) as acquired:
                    result["acquired"] = acquired
                    kb.create_task(conn, title="in-tick")
                result["done"] = True
            except BaseException as exc:  # health: allow BLE001 -- best-effort fork boundary: a failure falls back to the documented default and never breaks the turn
                result["err"] = exc
            finally:
                conn.close()

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(30)
        self.assertFalse(t.is_alive(), "deadlock: write inside the dispatcher tick hung")
        self.assertNotIn("err", result)
        self.assertTrue(result.get("acquired"))
        self.assertEqual(self._count(), 1)

    def test_lock_released_after_exception(self):
        self._enable(True)
        conn = kc.connect(db_path=self.db)
        try:
            with self.assertRaises(RuntimeError):
                with kb.write_txn(conn):
                    raise RuntimeError("boom")
        finally:
            conn.close()
        self.assertTrue(self.lock_file.exists())
        with self.lock_file.open("a+b") as h:
            fcntl.flock(h.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(h.fileno(), fcntl.LOCK_UN)


if __name__ == "__main__":
    unittest.main()
