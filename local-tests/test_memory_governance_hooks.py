"""Memory governance hooks and the memory-audit plugin (finding 7973f0c629bb)."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli import plugins as pmod
from tools.memory_tool import MemoryStore, memory_tool

SECRET = "the audit trail must never hold this sentence"


class MemoryGovernanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        pmod._reset_plugin_managers_for_tests()
        self.addCleanup(pmod._reset_plugin_managers_for_tests)
        self.events = []

    def _enable(self, *names):
        (self.home / "config.yaml").write_text("plugins:\n  enabled: [" + ", ".join(names) + "]\n")

    def _store(self):
        store = MemoryStore()
        store.load_from_disk()
        return store

    def _call(self, store, content, action="add", **kw):
        return json.loads(memory_tool(action=action, target="memory", content=content, store=store, **kw))

    def _hook(self, name, fn):
        pmod.get_plugin_manager()._hooks.setdefault(name, []).append(fn)

    def test_no_governor_write_is_unchanged(self):
        self._enable()
        store = self._store()
        self.assertTrue(self._call(store, "plain fact")["success"])
        self.assertEqual(store._read_file(self.home / "memories" / "MEMORY.md"), ["plain fact"])
        self.assertFalse((self.home / "logs" / "memory-audit.jsonl").exists())

    def test_hook_order_pre_then_write_then_post(self):
        self._enable()
        store = self._store()
        path = self.home / "memories" / "MEMORY.md"

        def pre(**kw):
            self.events.append(("pre", path.exists() and path.read_text()))
            return {"action": "allow"}

        def post(**kw):
            self.events.append(("post", path.read_text(), kw["action"], kw["content"]))

        self._hook("pre_memory_write", pre)
        self._hook("post_memory_write", post)
        self.assertTrue(self._call(store, "ordered fact")["success"])
        self.assertEqual([e[0] for e in self.events], ["pre", "post"])
        self.assertFalse(self.events[0][1])
        self.assertIn("ordered fact", self.events[1][1])
        self.assertEqual(self.events[1][2:], ("add", "ordered fact"))

    def test_pre_hook_can_block_and_failure_blocks(self):
        self._enable()
        store = self._store()
        self._hook("pre_memory_write", lambda **kw: {"action": "block", "message": "no"})
        result = self._call(store, "blocked fact")
        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "no")
        self.assertFalse((self.home / "memories" / "MEMORY.md").exists())

    def test_abstaining_governor_fails_closed(self):
        self._enable()
        store = self._store()
        self._hook("pre_memory_write", lambda **kw: None)
        self.assertFalse(self._call(store, "undecided fact")["success"])

    def test_plugin_writes_hash_line_without_content(self):
        self._enable("memory-audit")
        store = self._store()
        self.assertTrue(self._call(store, SECRET)["success"])
        log = self.home / "logs" / "memory-audit.jsonl"
        raw = log.read_text()
        self.assertNotIn(SECRET, raw)
        line = json.loads(raw.splitlines()[0])
        self.assertEqual(line["action"], "add")
        self.assertEqual(line["target"], "memory")
        self.assertIn("ts", line)
        expected = hashlib.sha256(("\n".join([SECRET, ""])).encode()).hexdigest()
        self.assertEqual(line["sha256"], expected)

    def test_plugin_is_off_unless_enabled(self):
        self._enable()
        store = self._store()
        self._call(store, "no plugin fact")
        self.assertFalse((self.home / "logs" / "memory-audit.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
