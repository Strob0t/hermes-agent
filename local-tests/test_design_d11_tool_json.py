"""K11 (R18): the goal tool handlers return a JSON string, also on success."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli import goals

SID = "design-d11-session"


def _json_dict(raw):
    if not isinstance(raw, str):
        return False
    try:
        return isinstance(json.loads(raw), dict)
    except ValueError:
        return False


class TestD11ToolJson(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / ".hermes"
        home.mkdir()
        cfg = {"agent_tools": True, "multi": True}
        (home / "config.yaml").write_text(json.dumps({"goals": cfg}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def test_d11_goal_tools_return_json(self):
        """R18, base 74e7f8123b tools/AGENTS.md:17-18: "All handlers return a JSON string".

        goal_set, goal_status, goal_progress, goal_decision and goal_block must each return
        a str that json.loads parses to a dict.
        """
        import tools.goal_tools as goal_tools

        results = {
            "goal_set": goal_tools.goal_set(
                [{"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"}],
                session_id=SID),
            "goal_status": goal_tools.goal_status(session_id=SID),
            "goal_progress": goal_tools.goal_progress(
                "a", "read the log", "write the file", evidence="git log", session_id=SID),
            "goal_decision": goal_tools.goal_decision(
                "a", "which format?", options=["md", "rst"], recommendation="md",
                session_id=SID),
            "goal_block": goal_tools.goal_block(
                "a", "the repo is read-only; tried twice", session_id=SID),
        }

        not_json = {name: raw[:80] for name, raw in results.items() if not _json_dict(raw)}
        assert not not_json, f"R18: handlers return no JSON dict: {not_json}"

    def test_d11_errors_are_json(self):
        """Companion: an unknown item id in goal_progress returns JSON with key error."""
        import tools.goal_tools as goal_tools

        goal_tools.goal_set(
            [{"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"}],
            session_id=SID)

        raw = goal_tools.goal_progress("nope", "step", "next", session_id=SID)

        assert _json_dict(raw), raw
        assert "error" in json.loads(raw)
