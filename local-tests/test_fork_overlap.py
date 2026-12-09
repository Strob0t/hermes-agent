"""Tests of .github/scripts/fork_overlap.py, the overlap gate of the upstream sync workflow.

The script reads FORK_FEATURES.md, keeps the ``A`` paths and the keywords of every feature and
checks them against ``git diff --name-only <base> <target>`` and the release notes. The tests run
it in a small temporary git repository with 3 features:
 - a file hit: upstream changes a path that the feature added;
 - a keyword hit: a release note contains a keyword of the feature (whole word, case-insensitive);
 - no hit: the feature's ``A`` path and keywords appear nowhere.
They also show that an ``M`` path does not count and that the exit code stays 0.
"""
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, ".github", "scripts", "fork_overlap.py")

FEATURES = """# FORK_FEATURES

## Rules

- Overlap: only `A` paths and keywords count.

## Feature file hit
- files: A fork/added_here.py; M shared/touched.py
- keywords: unlikelyfeaturewordone
- decision: fork

## Feature keyword hit
- files: A fork/never_touched.py
- keywords: Sandbox Rollout, otherword
- decision: fork

## Feature no hit
- files: A fork/quiet.py
- keywords: nothingmatcheshere
- decision: fork
"""


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True, timeout=60)


def write(repo, rel, text):
    path = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class ForkOverlapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "user.email", "t@example.invalid")

        # base commit: the fork paths and a shared file exist
        write(self.repo, "fork/added_here.py", "base\n")
        write(self.repo, "fork/never_touched.py", "base\n")
        write(self.repo, "fork/quiet.py", "base\n")
        write(self.repo, "shared/touched.py", "base\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = subprocess.run(
            ["git", "-C", self.repo, "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=60,
        ).stdout.strip()

        # target commit: upstream touches one A path and one M path
        write(self.repo, "fork/added_here.py", "upstream change\n")
        write(self.repo, "shared/touched.py", "upstream change\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "target")
        self.target = subprocess.run(
            ["git", "-C", self.repo, "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=60,
        ).stdout.strip()

        self.features = os.path.join(self.repo, "FORK_FEATURES.md")
        with open(self.features, "w", encoding="utf-8") as handle:
            handle.write(FEATURES)
        self.notes = os.path.join(self.repo, "notes.md")
        with open(self.notes, "w", encoding="utf-8") as handle:
            # different case than the feature list, and a word that only contains a keyword
            handle.write("## v9.9.9\n\n- Added SANDBOX ROLLOUT support.\n- nothingmatchesherexx stays.\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, notes=None):
        cmd = [
            sys.executable, SCRIPT,
            "--features", self.features,
            "--base", self.base,
            "--target", self.target,
        ]
        if notes is not None:
            cmd += ["--notes", notes]
        proc = subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True, check=False, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.splitlines()

    def test_file_and_keyword_hits(self):
        lines = self.run_script(self.notes)
        self.assertIn("HIT Feature file hit file fork/added_here.py", lines)
        self.assertIn("HIT Feature keyword hit keyword Sandbox Rollout", lines)
        self.assertEqual(lines[-1], "OVERLAP 2")

    def test_no_hit_feature_and_m_path_are_quiet(self):
        lines = self.run_script(self.notes)
        hits = [l for l in lines if l.startswith("HIT ")]
        self.assertFalse([l for l in hits if "Feature no hit" in l], hits)
        # the M path of the first feature changed upstream but must not produce a hit
        self.assertFalse([l for l in hits if "shared/touched.py" in l], hits)
        # a keyword inside a longer word is not a whole-word match
        self.assertFalse([l for l in hits if "nothingmatcheshere" in l], hits)

    def test_without_notes_only_the_file_hit_remains(self):
        lines = self.run_script(None)
        self.assertEqual(lines, ["HIT Feature file hit file fork/added_here.py", "OVERLAP 1"])


if __name__ == "__main__":
    unittest.main()
