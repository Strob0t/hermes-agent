"""Opt-in tiered hot/warm/cold memory index (finding d3214073705c)."""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _settle_writers import wait_for_detached_children
from hermes_cli.config_defaults import DEFAULT_CONFIG
from tools.memory_tool import ENTRY_DELIMITER, MemoryStore

ENTRIES = ["first fact", "second fact", "third fact"]


class TieredMemoryIndexTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(wait_for_detached_children)
        self.home = Path(tmp.name) / ".hermes"
        (self.home / "memories").mkdir(parents=True)
        (self.home / "memories" / "MEMORY.md").write_text(ENTRY_DELIMITER.join(ENTRIES), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.db = self.home / "memories" / "memory_index.sqlite3"

    def _enable(self, on=True):
        (self.home / "config.yaml").write_text(f"memory:\n  tiered:\n    enabled: {str(on).lower()}\n")

    def _snapshot(self):
        store = MemoryStore()
        store.load_from_disk()
        return store.format_for_system_prompt("memory")

    def _hermes(self, *argv):
        from hermes_cli.main import main
        out = io.StringIO()
        with patch.object(sys, "argv", ["hermes", *argv]), contextlib.redirect_stdout(out):
            with contextlib.suppress(SystemExit):
                main()
        return out.getvalue()

    def _set_tier(self, content, tier):
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE memory_index_entries SET tier = ? WHERE content = ?", (tier, content))

    def test_default_is_off(self):
        self.assertIs(DEFAULT_CONFIG["memory"]["tiered"]["enabled"], False)

    def test_off_builds_no_index_and_keeps_file_order(self):
        self._enable(False)
        text = self._snapshot() or ""
        self.assertFalse(self.db.exists())
        self.assertEqual([text.index(e) for e in ENTRIES], sorted(text.index(e) for e in ENTRIES))

    def test_on_orders_snapshot_hot_warm_cold_at_session_start(self):
        self._enable()
        self._snapshot()
        self.assertTrue(self.db.exists())
        self._set_tier("third fact", "hot")
        self._set_tier("first fact", "cold")
        store = MemoryStore()
        store.load_from_disk()
        text = store.format_for_system_prompt("memory") or ""
        self.assertLess(text.index("third fact"), text.index("second fact"))
        self.assertLess(text.index("second fact"), text.index("first fact"))
        self._set_tier("first fact", "hot")
        self.assertEqual(store.format_for_system_prompt("memory"), text)

    def test_sensitive_entry_is_not_indexed(self):
        self._enable()
        path = self.home / "memories" / "MEMORY.md"
        path.write_text(ENTRY_DELIMITER.join([*ENTRIES, "password is hunter2hunter2"]), encoding="utf-8")
        self._snapshot()
        with sqlite3.connect(self.db) as conn:
            rows = [r[0] for r in conn.execute("SELECT content FROM memory_index_entries")]
        self.assertEqual(sorted(rows), sorted(ENTRIES))

    def test_cli_index_rebuild_and_dream(self):
        self._enable()
        self.assertIn("Exists:  False", self._hermes("memory", "index"))
        self.assertIn("Scanned entries:   3", self._hermes("memory", "rebuild"))
        self.assertIn("memory:warm: 3", self._hermes("memory", "index"))
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE memory_index_entries SET updated_at = updated_at - ? WHERE content = 'first fact'",
                         (200 * 86400,))
        proposal = json.loads(self._hermes("memory", "dream"))
        self.assertEqual([c["to"] for c in proposal["tier_changes"] if c["content_preview"] == "first fact"], ["cold"])
        self.assertNotIn("cold", self._hermes("memory", "index"))
        self._hermes("memory", "dream", "--apply")
        self.assertIn("memory:cold: 1", self._hermes("memory", "index"))
        self.assertEqual((self.home / "memories" / "MEMORY.md").read_text(encoding="utf-8"),
                         ENTRY_DELIMITER.join(ENTRIES))


if __name__ == "__main__":
    unittest.main()
