import importlib.util
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "fork_audit.py")


def git(repo, *a):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                          check=True, capture_output=True, text=True, encoding="utf-8", timeout=120).stdout.strip()

_spec = importlib.util.spec_from_file_location("fork_audit_under_test", SCRIPT)
fork_audit = importlib.util.module_from_spec(_spec)  # ty: ignore[invalid-argument-type]  # the script path always exists
_spec.loader.exec_module(fork_audit)  # ty: ignore[missing-union-attribute]  # the script path always exists


class ForkAuditTest(unittest.TestCase):
    def test_unresolved_toolsets_diagnostic_is_not_an_entry(self):
        old = '"tools": [\n "a"\n],\n"toolsets_unresolved": {\n "x": [\n  "gone"\n ]\n}\n'
        new = '"tools": [\n "a"\n],\n"toolsets_unresolved": {}\n'
        lost = fork_audit.surface_entries(old) - fork_audit.surface_entries(new)
        self.assertEqual(lost, set())
        self.assertIn(("\"tools\":", "["), fork_audit.surface_entries(new))

    def test_missing_line(self):
        with tempfile.TemporaryDirectory() as d:
            repo = os.path.join(d, "r")
            os.mkdir(repo)
            git(repo, "init", "-q", "-b", "main")
            f = os.path.join(repo, "mod.py")
            open(f, "w", encoding="utf-8").write("BASE_LINE_NUMBER_ONE = 0\n")
            git(repo, "add", "."), git(repo, "commit", "-qm", "u1")
            git(repo, "tag", "u1")
            open(f, "a", encoding="utf-8").write("FORK_ONLY_MARKER_LINE = 1\n")
            git(repo, "commit", "-qam", "fork")
            old = git(repo, "rev-parse", "HEAD")
            git(repo, "checkout", "-q", "--detach", "u1")
            open(f, "a", encoding="utf-8").write("UPSTREAM_NEW_LINE_VALUE = 2\n")
            git(repo, "commit", "-qam", "u2")
            git(repo, "tag", "u2")
            new = git(repo, "rev-parse", "HEAD")
            out = os.path.join(d, "out")
            r = subprocess.run(["python3", SCRIPT, "--old", old, "--new", new, "--upstream-old", "u1",
                                "--upstream-new", "u2", "--out", out], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(os.path.join(out, "summary.txt")))
            rows = open(os.path.join(out, "lines.tsv"), encoding="utf-8").read()
            self.assertIn("FORK_ONLY_MARKER_LINE = 1\tmissing", rows)
            self.assertIn("missing_lines=1", open(os.path.join(out, "summary.txt"), encoding="utf-8").read())
            self.assertFalse(os.path.exists(os.path.join(out, "wt-old")))


if __name__ == "__main__":
    unittest.main()
