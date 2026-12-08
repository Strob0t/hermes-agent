"""D9 (R1, R2): every ``goals.*`` key that the code reads has a default in the loaded config."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from hermes_cli.config import load_config
from hermes_cli.config_defaults import DEFAULT_CONFIG

READ_BY_OPTION = ("requeue_during_compress", "resume_on_start", "max_restart_resumes", "park_on_background",
                  "relay_judge_feedback", "multi", "agent_tools", "owner_gate", "max_turns")


class TestD9ConfigDefaults(unittest.TestCase):
    def test_d9_requeue_during_compress_has_a_default(self):
        """R1: new behaviour is a config.yaml key in DEFAULT_CONFIG with a default."""
        assert "requeue_during_compress" in DEFAULT_CONFIG["goals"], (
            "R1: goals.requeue_during_compress is read with _goals_option but has no DEFAULT_CONFIG entry")

    def test_d9_every_key_that_the_code_reads_has_a_default(self):
        """R2: with no user config, load_config() gives every goals.* key that the code reads."""
        with tempfile.TemporaryDirectory(dir="/tmp") as home, patch.dict(os.environ, {"HERMES_HOME": home}):
            loaded = load_config().get("goals") or {}
        missing = sorted(k for k in READ_BY_OPTION if k not in loaded)

        assert not missing, f"R1/R2: goals keys read by the code without a default: {missing}"
