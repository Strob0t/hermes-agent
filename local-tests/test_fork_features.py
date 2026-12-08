"""scripts/fork_features_check.py: each FORK_FEATURES.md anchor (A file, test, config key) exists."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "fork_features_check.py"


class ForkFeaturesCheckTest(unittest.TestCase):
    def _run(self, root: Path) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HERMES_HOME=home, PYTHONPATH=str(ROOT))
            code = (
                f"import sys; sys.path.insert(0, {str(SCRIPT.parent)!r}); import fork_features_check as c; "
                f"from pathlib import Path; m = c.check(Path({str(root)!r})); "
                "print('\\n'.join(m) or 'FORK-FEATURES: OK'); sys.exit(1 if m else 0)"
            )
            return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                                  text=True, encoding="utf-8", timeout=120, check=False)

    def test_repo_anchors_exist(self):
        if not (ROOT / ".git").exists() and not (ROOT / "FORK_FEATURES.md").exists():
            self.skipTest("stripped image without repo checkout")
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HERMES_HOME=home, PYTHONPATH=str(ROOT))
            proc = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT, env=env,
                                  capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("FORK-FEATURES: OK", proc.stdout)

    def test_miss_reported_and_retired_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hermes_cli").mkdir()
            (root / "hermes_cli" / "__init__.py").write_text("")
            (root / "hermes_cli" / "config_defaults.py").write_text(
                "DEFAULT_CONFIG = {'goals': {'judge': {'mode': 'llm'}}}\n")
            (root / "present.py").write_text("")
            (root / "FORK_FEATURES.md").write_text(
                "## Rules\n- Overlap: x\n\n"
                "## Live\n- files: A present.py; A gone.py; M other.py\n"
                "- tests: present.py; missing_test.py\n"
                "- config: goals.judge.mode, goals.judge.nokey\n- decision: fork\n\n"
                "## Old\n- files: A old.py\n- tests: old_test.py\n"
                "- config: goals.old.key\n- decision: retired by K1\n")
            proc = self._run(root)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), [
            "MISS Live file gone.py",
            "MISS Live test missing_test.py",
            "MISS Live config goals.judge.nokey",
        ])


if __name__ == "__main__":
    unittest.main()
