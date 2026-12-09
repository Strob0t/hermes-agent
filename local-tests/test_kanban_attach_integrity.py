# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the local kanban attachment-integrity patch (finding 5e64810f44a7).

The patch records a sha256 for each stored kanban attachment and checks the blob on disk before the row
is inserted. It adds two opt-in parts: the path-based ``kanban_attach_file`` tool
(``kanban.attach_file_tool``) and the fabricated-path check in ``kanban_attach``
(``kanban.attach_path_heuristic``). The tests show:
 - a stored attachment gets the sha256 of its bytes, and a content type that is never empty;
 - a read-back mismatch raises the existing ``AttachmentIntegrityError``, inserts no row and leaves no blob;
 - a database from the base schema (no ``sha256`` column) gets the column by migration, old rows stay valid;
 - ``derive_content_type`` gives a fallback type for ``.md`` and an unknown extension;
 - with the default config the ``kanban_attach_file`` tool is not offered, its handler refuses, and a
   path-like payload is stored by ``kanban_attach``;
 - with the keys on, the tool attaches a real file, rejects a missing path, and ``kanban_attach`` refuses a
   path-like payload.
Each test uses its own temp HERMES_HOME; nothing is written to ``~/.hermes/``.
"""
import base64
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli import kanban_db as kb
import hermes_cli.kanban_db_connect as kc
from persistence.gateway.hosted_rooms import AttachmentIntegrityError
from tools import kanban_tools as kt

ENV_KEYS = ("HERMES_HOME", "HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD", "HERMES_KANBAN_TASK", "HERMES_KANBAN_RUN_ID")


class AttachIntegrityBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self._env = {k: os.environ.get(k) for k in ENV_KEYS}
        self.addCleanup(self._restore)
        os.environ["HERMES_HOME"] = str(self.home)
        for k in ENV_KEYS[1:]:
            os.environ.pop(k, None)
        self.db = self.home / "kanban.db"
        kb.init_db(self.db)
        self.conn = kc.connect(db_path=self.db)
        self.addCleanup(self.conn.close)
        self.task = kb.create_task(self.conn, title="t")

    def _restore(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def set_config(self, **kanban):
        lines = ["kanban:"] + [f"  {k}: {str(v).lower()}" for k, v in kanban.items()]
        (self.home / "config.yaml").write_text("\n".join(lines) + "\n")

    def rows(self):
        return self.conn.execute("SELECT * FROM task_attachments").fetchall()


class StoreAttachmentTest(AttachIntegrityBase):
    def test_sha256_of_bytes_is_stored(self):
        data = b"hello attachment\x00\x01"
        att_id = kb.store_attachment_bytes(self.conn, self.task, "a.bin", data, board=None)
        att = kb.get_attachment(self.conn, att_id)
        self.assertEqual(att.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(att.size, len(data))
        self.assertEqual(att.content_type, "application/octet-stream")
        self.assertEqual(Path(att.stored_path).read_bytes(), data)

    def test_read_back_mismatch_raises_and_inserts_no_row(self):
        data = b"x" * 100
        real_read = Path.read_bytes

        def corrupt_read(path):
            blob = real_read(path)
            return blob[:-1] if path.parent.name == self.task else blob

        with patch.object(Path, "read_bytes", corrupt_read):
            with self.assertRaises(AttachmentIntegrityError):
                kb.store_attachment_bytes(self.conn, self.task, "bad.bin", data)
        self.assertEqual(self.rows(), [])
        blobs = [p for p in self.home.rglob("bad.bin")]
        self.assertEqual(blobs, [])

    def test_expected_sha256_mismatch_raises(self):
        with self.assertRaises(AttachmentIntegrityError):
            kb.store_attachment_bytes(self.conn, self.task, "a.bin", b"abc", expected_sha256="0" * 64)
        self.assertEqual(self.rows(), [])

    def test_integrity_error_is_the_existing_class(self):
        from gateway.hosted_room_attachments import AttachmentIntegrityError as gateway_cls

        self.assertIs(kb.AttachmentIntegrityError, gateway_cls)


class MigrationTest(unittest.TestCase):
    def test_base_schema_db_gets_sha256_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            old = os.environ.get("HERMES_HOME")
            os.environ["HERMES_HOME"] = str(home)
            try:
                db = home / "kanban.db"
                kb.init_db(db)
                raw = sqlite3.connect(db)
                raw.execute("DROP TABLE task_attachments")
                raw.execute(
                    "CREATE TABLE task_attachments (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
                    "filename TEXT NOT NULL, stored_path TEXT NOT NULL, content_type TEXT, "
                    "size INTEGER NOT NULL DEFAULT 0, uploaded_by TEXT, created_at INTEGER NOT NULL)")
                raw.execute(
                    "INSERT INTO task_attachments (task_id, filename, stored_path, size, created_at) "
                    "VALUES ('t_old', 'old.txt', '/x/old.txt', 3, 1)")
                raw.commit()
                raw.close()
                kb.init_db(db)
                conn = kc.connect(db_path=db)
                try:
                    cols = {r["name"] for r in conn.execute("PRAGMA table_info(task_attachments)")}
                    self.assertIn("sha256", cols)
                    old_att = kb.list_attachments(conn, "t_old")[0]
                    self.assertIsNone(old_att.sha256)
                    self.assertEqual(old_att.filename, "old.txt")
                    task = kb.create_task(conn, title="new")
                    att_id = kb.store_attachment_bytes(conn, task, "n.txt", b"new")
                    self.assertEqual(kb.get_attachment(conn, att_id).sha256, hashlib.sha256(b"new").hexdigest())
                finally:
                    conn.close()
            finally:
                if old is None:
                    os.environ.pop("HERMES_HOME", None)
                else:
                    os.environ["HERMES_HOME"] = old


class DeriveContentTypeTest(unittest.TestCase):
    def test_fallbacks(self):
        self.assertEqual(kb.derive_content_type("notes.md", None), "text/markdown")
        self.assertEqual(kb.derive_content_type("blob.zzzunknown", None), "application/octet-stream")
        self.assertEqual(kb.derive_content_type("noext", ""), "application/octet-stream")
        self.assertEqual(kb.derive_content_type("a.md", "text/x-custom"), "text/x-custom")
        self.assertEqual(kb.derive_content_type("a.pdf", None), "application/pdf")
        self.assertEqual(kb.MIMETYPE_FALLBACKS["md"], "text/markdown")


class OptInToolTest(AttachIntegrityBase):
    def setUp(self):
        super().setUp()
        os.environ["HERMES_KANBAN_TASK"] = self.task
        self.src = self.home / "report.md"
        self.src.write_bytes(b"# real report\n")

    def call(self, handler, **args):
        return json.loads(handler(args))

    def test_default_config_has_no_tool_and_no_heuristic(self):
        from hermes_cli.config import DEFAULT_CONFIG

        self.assertIs(DEFAULT_CONFIG["kanban"]["attach_file_tool"], False)
        self.assertIs(DEFAULT_CONFIG["kanban"]["attach_path_heuristic"], False)
        self.assertFalse(kt._check_attach_file_mode())
        res = self.call(kt._handle_attach_file, task_id=self.task, path=str(self.src))
        self.assertIn("error", res)
        self.assertEqual(self.rows(), [])
        payload = base64.b64encode(b"/home/user/report.pdf").decode()
        res = self.call(kt._handle_attach, task_id=self.task, filename="x.txt", content_base64=payload)
        self.assertNotIn("error", res)
        self.assertEqual(len(self.rows()), 1)

    def test_heuristic_on_refuses_path_like_payload(self):
        self.set_config(attach_path_heuristic=True)
        payload = base64.b64encode(b"/android/../").decode()
        res = self.call(kt._handle_attach, task_id=self.task, filename="x.bin", content_base64=payload)
        self.assertIn("error", res)
        self.assertEqual(self.rows(), [])
        real = base64.b64encode(b"plain text content").decode()
        res = self.call(kt._handle_attach, task_id=self.task, filename="y.txt", content_base64=real)
        self.assertNotIn("error", res)
        self.assertEqual(len(self.rows()), 1)

    def test_tool_on_attaches_real_file_and_rejects_missing_path(self):
        self.set_config(attach_file_tool=True)
        self.assertTrue(kt._check_attach_file_mode())
        res = self.call(kt._handle_attach_file, task_id=self.task, path=str(self.src))
        self.assertNotIn("error", res)
        digest = hashlib.sha256(b"# real report\n").hexdigest()
        self.assertEqual(res["sha256"], digest)
        self.assertEqual(res["content_type"], "text/markdown")
        att = kb.get_attachment(self.conn, res["attachment_id"])
        self.assertEqual(att.sha256, digest)
        self.assertEqual(Path(att.stored_path).read_bytes(), b"# real report\n")
        before = len(self.rows())
        res = self.call(kt._handle_attach_file, task_id=self.task, path=str(self.home / "missing.txt"))
        self.assertIn("error", res)
        self.assertEqual(len(self.rows()), before)


if __name__ == "__main__":
    unittest.main()
