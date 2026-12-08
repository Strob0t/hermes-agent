"""M1 fork surface guard: every golden fork entry must exist at runtime."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "local-tests" / "fork_surface.json"
SCRIPT = ROOT / "scripts" / "fork_surface.py"


class ForkSurfaceTest(unittest.TestCase):
    def test_golden_surface_present_and_toolsets_resolve(self):
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if k != "HERMES_HOME"}
            env["HERMES_HOME"] = home
            env["PYTHONPATH"] = str(ROOT)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--compare", str(GOLDEN)],
                cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300, check=False,
            )
        bad = [
            ln for ln in proc.stdout.splitlines()
            if ln.startswith(("MISSING ", "UNRESOLVED "))
        ]
        self.assertEqual(
            (proc.returncode, bad), (0, []),
            "fork surface drift:\n" + "\n".join(bad) + "\n" + proc.stderr[-1500:],
        )
        self.assertIn("FORK-SURFACE: OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
