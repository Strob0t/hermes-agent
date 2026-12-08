"""The overlap gate counts a new explicit registry (M5)."""

import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "scripts", "fork_overlap.py"
)

REGISTRY = (
    "import os\n"
    "\n"
    '_TOOL_MODULES = ("tools.a", "tools.b", "tools.c")\n'
    "\n"
    "\n"
    "def load():\n"
    "    return list(_TOOL_MODULES)\n"
)


class OverlapRegistryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = self._tmp.name
        self.git("init", "-q")
        self.write("FORK_FEATURES.md", "# Fork features\n\n## demo\n- files: A demo/x.py\n- keywords: none\n")
        self.write("tools/registry.py", "import os\n\n\ndef load():\n    return []\n")
        self.base = self.commit("base")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        env = dict(
            os.environ,
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.invalid",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.invalid",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
        )
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=env, capture_output=True, text=True, check=True, timeout=120
        ).stdout.strip()

    def write(self, rel, text):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def commit(self, subject):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def run_gate(self, target):
        proc = subprocess.run(
            [sys.executable, SCRIPT, "--features", "FORK_FEATURES.md", "--base", self.base, "--target", target],
            cwd=self.repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.splitlines()

    @staticmethod
    def overlap(lines):
        return int([line for line in lines if line.startswith("OVERLAP ")][-1].split()[1])

    def test_new_module_registry_is_a_hit(self):
        self.write("tools/registry.py", REGISTRY)
        target = self.commit("feat(tools): load tool modules")
        lines = self.run_gate(target)
        self.assertIn("HIT registry tools/registry.py:_TOOL_MODULES", lines)
        self.assertGreaterEqual(self.overlap(lines), 1)

    def test_comment_change_is_no_registry_hit(self):
        self.write("tools/registry.py", "import os\n\n\ndef load():\n    # no tools yet\n    return []\n")
        target = self.commit("docs(tools): comment")
        lines = self.run_gate(target)
        self.assertEqual([line for line in lines if line.startswith("HIT registry")], [])
        self.assertEqual(self.overlap(lines), 0)

    def test_commit_subject_is_a_hit(self):
        self.write("tools/registry.py", "import os\n\n\ndef load():\n    return ['x']\n")
        target = self.commit("refactor(tools): an explicit list of tool modules replaces the folder scan")
        lines = self.run_gate(target)
        self.assertTrue(any(line.startswith("HIT registry commit ") for line in lines), lines)
        self.assertGreaterEqual(self.overlap(lines), 1)


if __name__ == "__main__":
    unittest.main()
