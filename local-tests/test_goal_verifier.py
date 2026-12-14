# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests for hermes_cli/goal_verifier.py — opt-in read-only verifier judge (goals.judge.mode)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class HomeCase(unittest.TestCase):
    """Isolated HERMES_HOME + config.yaml so goal state and config reads stay in the tmp dir."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        self.hermes_home = tmp_path / ".hermes"
        self.hermes_home.mkdir()
        p = patch.object(Path, "home", lambda: tmp_path)
        p.start()
        self.addCleanup(p.stop)
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.hermes_home)})
        env.start()
        self.addCleanup(env.stop)

        from hermes_cli.goals import manager as goals

        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)


def _write_config(home, text: str) -> None:
    (home / "config.yaml").write_text(text, encoding="utf-8")


class _FakeService:
    """Stands in for SubagentLifecycleService: records the request, replays a canned summary."""

    def __init__(self, summary, *, completed: bool = True):
        self._summary = summary
        self._completed = completed
        self.requests: list = []
        self.wait_timeouts: list = []

    def launch(self, request):
        self.requests.append(request)
        return {"subagent_id": "fake-verifier-1"}

    def wait(self, handle, *, timeout_seconds=None):
        self.wait_timeouts.append(timeout_seconds)
        return SimpleNamespace(completed=self._completed, timed_out=not self._completed)

    def result(self, handle):
        return SimpleNamespace(summary=self._summary)


class TestRunVerifier(HomeCase):
    def test_read_only_request_and_done_verdict(self):
        """Only read toolsets, role leaf, the goal text is in the request, verdict comes back done."""
        from hermes_cli import goal_verifier

        service = _FakeService(json.dumps({"verdict": "done", "reason": "file exists"}))
        out = goal_verifier.run_verifier(
            "create /tmp/report.txt", "I created the file.", service=service
        )

        self.assertEqual(len(service.requests), 1)
        request = service.requests[0]
        self.assertLessEqual(set(request.allowed_toolsets), set(goal_verifier.VERIFIER_TOOLSETS))
        self.assertTrue(set(request.allowed_toolsets))
        self.assertNotIn("write_file", set(request.allowed_toolsets))
        self.assertEqual(request.role, "leaf")
        self.assertIn("create /tmp/report.txt", request.goal)

        self.assertIsNotNone(out)
        verdict, reason, parse_failed, wait_directive, transport_failed = out
        self.assertEqual(verdict, "done")
        self.assertTrue(reason.startswith("verifier: "))
        self.assertIn("file exists", reason)
        self.assertIs(parse_failed, False)
        self.assertIsNone(wait_directive)
        self.assertIs(transport_failed, False)

    def test_incomplete_child_returns_none(self):
        """wait() reporting completed=False means no verdict — the caller falls back."""
        from hermes_cli import goal_verifier

        service = _FakeService(
            json.dumps({"verdict": "done", "reason": "ignore me"}), completed=False
        )
        self.assertIsNone(goal_verifier.run_verifier("goal", "response", service=service))

    def test_non_json_summary_returns_none(self):
        """A child answer without a JSON object yields no verdict (never a silent done)."""
        from hermes_cli import goal_verifier

        service = _FakeService("I had a look around and it seems fine to me")
        self.assertIsNone(goal_verifier.run_verifier("goal", "response", service=service))


class TestJudgeMode(HomeCase):
    def test_default_mode_is_llm(self):
        from hermes_cli import goal_verifier

        self.assertEqual(goal_verifier.judge_mode(), "llm")

    def test_verifier_mode_from_config(self):
        from hermes_cli import goal_verifier

        _write_config(self.hermes_home, "goals:\n  judge:\n    mode: verifier\n")
        self.assertEqual(goal_verifier.judge_mode(), "verifier")

    def test_garbage_mode_falls_back_to_llm(self):
        from hermes_cli import goal_verifier

        _write_config(self.hermes_home, "goals:\n  judge:\n    mode: 17\n")
        self.assertEqual(goal_verifier.judge_mode(), "llm")


class TestEvaluateAfterTurnWiring(HomeCase):
    def test_verifier_mode_uses_verifier_verdict(self):
        """mode=verifier: the verifier decides and the LLM judge is never consulted."""
        from hermes_cli import goal_verifier
        from hermes_cli.goals import manager as goals
        from hermes_cli.goals import GoalManager

        _write_config(self.hermes_home, "goals:\n  judge:\n    mode: verifier\n")

        def _boom(*args, **kwargs):
            raise AssertionError("judge_goal must not run when the verifier gave a verdict")

        mgr = GoalManager(session_id="verifier-wins", default_max_turns=5)
        mgr.set("ship the thing")

        with patch.object(
            goal_verifier,
            "run_verifier",
            return_value=("done", "verifier: checked the file on disk", False, None, False),
        ), patch.object(goals, "judge_goal", _boom):
            decision = mgr.evaluate_after_turn("done boss")

        self.assertEqual(decision["verdict"], "done")
        self.assertEqual(mgr.state.status, "done")
        self.assertIn("checked the file on disk", decision["reason"])

    def test_verifier_unavailable_falls_back_to_llm_judge(self):
        """mode=verifier but no verdict: judge_goal runs exactly once and its verdict is used."""
        from hermes_cli import goal_verifier
        from hermes_cli.goals import manager as goals
        from hermes_cli.goals import GoalManager

        _write_config(self.hermes_home, "goals:\n  judge:\n    mode: verifier\n")

        mgr = GoalManager(session_id="verifier-fallback", default_max_turns=5)
        mgr.set("ship the thing")

        with patch.object(goal_verifier, "run_verifier", return_value=None) as run_verifier, patch.object(
            goals, "judge_goal", return_value=("done", "llm says so", False, None, False)
        ) as judge_goal:
            decision = mgr.evaluate_after_turn("done boss")

        self.assertEqual(run_verifier.call_count, 1)
        self.assertEqual(judge_goal.call_count, 1)
        self.assertEqual(decision["verdict"], "done")
        self.assertEqual(decision["reason"], "llm says so")
        self.assertEqual(mgr.state.status, "done")

    def test_default_mode_never_calls_verifier(self):
        """No config key: the verifier is not reached at all."""
        from hermes_cli import goal_verifier
        from hermes_cli.goals import manager as goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="default-llm", default_max_turns=5)
        mgr.set("ship the thing")

        with patch.object(
            goal_verifier,
            "run_verifier",
            side_effect=AssertionError("run_verifier must not run in the default llm mode"),
        ) as run_verifier, patch.object(
            goals, "judge_goal", return_value=("continue", "not yet", False, None, False)
        ) as judge_goal:
            decision = mgr.evaluate_after_turn("working on it")

        self.assertEqual(run_verifier.call_count, 0)
        self.assertEqual(judge_goal.call_count, 1)
        self.assertEqual(decision["verdict"], "continue")


class TestConfigDefault(HomeCase):
    def test_goals_judge_mode_default_is_declared(self):
        from hermes_cli.config_defaults import DEFAULT_CONFIG

        self.assertEqual(DEFAULT_CONFIG["goals"]["judge"]["mode"], "llm")
