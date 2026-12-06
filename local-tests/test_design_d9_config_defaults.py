"""D9 (R1, R2): every documented ``goals.*`` key that the code reads has a ``DEFAULT_CONFIG`` entry."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from hermes_cli.config_defaults import DEFAULT_CONFIG

DOC = Path(__file__).resolve().parents[1] / "website" / "docs" / "user-guide" / "features" / "goals.md"
READ_BY_OPTION = ("requeue_during_compress", "resume_on_start", "max_restart_resumes", "park_on_background",
                  "relay_judge_feedback", "multi", "agent_tools", "owner_gate", "api_server", "max_turns")


class TestD9ConfigDefaults(unittest.TestCase):
    def test_d9_requeue_during_compress_has_a_default(self):
        """R1: new behaviour is a config.yaml key in DEFAULT_CONFIG with a default."""
        assert "requeue_during_compress" in DEFAULT_CONFIG["goals"], (
            "R1: goals.requeue_during_compress is read with _goals_option but has no DEFAULT_CONFIG entry")

    def test_d9_every_documented_key_that_the_code_reads_has_a_default(self):
        """R2: the docs table of goals.* keys and DEFAULT_CONFIG["goals"] agree."""
        documented = set(re.findall(r"^\| `goals\.([a-z_]+)`", DOC.read_text(encoding="utf-8"), re.M))
        missing = sorted(k for k in documented & set(READ_BY_OPTION) if k not in DEFAULT_CONFIG["goals"])

        assert not missing, f"R1/R2: documented goals keys without a DEFAULT_CONFIG entry: {missing}"
