"""Tests for hermes_cli/goal_verifier.py — opt-in read-only verifier judge (goals.judge.mode)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME + config.yaml so goal state and config reads stay in the tmp dir."""
    from pathlib import Path

    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))

    from hermes_cli import goals

    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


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


class TestRunVerifier:
    def test_read_only_request_and_done_verdict(self, hermes_home):
        """Only read toolsets, role leaf, the goal text is in the request, verdict comes back done."""
        from hermes_cli import goal_verifier

        service = _FakeService(json.dumps({"verdict": "done", "reason": "file exists"}))
        out = goal_verifier.run_verifier(
            "create /tmp/report.txt", "I created the file.", service=service
        )

        assert len(service.requests) == 1
        request = service.requests[0]
        assert set(request.allowed_toolsets) <= set(goal_verifier.VERIFIER_TOOLSETS)
        assert set(request.allowed_toolsets)
        assert "write_file" not in set(request.allowed_toolsets)
        assert request.role == "leaf"
        assert "create /tmp/report.txt" in request.goal

        assert out is not None
        verdict, reason, parse_failed, wait_directive, transport_failed = out
        assert verdict == "done"
        assert reason.startswith("verifier: ")
        assert "file exists" in reason
        assert parse_failed is False
        assert wait_directive is None
        assert transport_failed is False

    def test_incomplete_child_returns_none(self, hermes_home):
        """wait() reporting completed=False means no verdict — the caller falls back."""
        from hermes_cli import goal_verifier

        service = _FakeService(
            json.dumps({"verdict": "done", "reason": "ignore me"}), completed=False
        )
        assert goal_verifier.run_verifier("goal", "response", service=service) is None

    def test_non_json_summary_returns_none(self, hermes_home):
        """A child answer without a JSON object yields no verdict (never a silent done)."""
        from hermes_cli import goal_verifier

        service = _FakeService("I had a look around and it seems fine to me")
        assert goal_verifier.run_verifier("goal", "response", service=service) is None


class TestJudgeMode:
    def test_default_mode_is_llm(self, hermes_home):
        from hermes_cli import goal_verifier

        assert goal_verifier.judge_mode() == "llm"

    def test_verifier_mode_from_config(self, hermes_home):
        from hermes_cli import goal_verifier

        _write_config(hermes_home, "goals:\n  judge:\n    mode: verifier\n")
        assert goal_verifier.judge_mode() == "verifier"

    def test_garbage_mode_falls_back_to_llm(self, hermes_home):
        from hermes_cli import goal_verifier

        _write_config(hermes_home, "goals:\n  judge:\n    mode: 17\n")
        assert goal_verifier.judge_mode() == "llm"


class TestEvaluateAfterTurnWiring:
    def test_verifier_mode_uses_verifier_verdict(self, hermes_home):
        """mode=verifier: the verifier decides and the LLM judge is never consulted."""
        from hermes_cli import goal_verifier, goals
        from hermes_cli.goals import GoalManager

        _write_config(hermes_home, "goals:\n  judge:\n    mode: verifier\n")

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

        assert decision["verdict"] == "done"
        assert mgr.state.status == "done"
        assert "checked the file on disk" in decision["reason"]

    def test_verifier_unavailable_falls_back_to_llm_judge(self, hermes_home):
        """mode=verifier but no verdict: judge_goal runs exactly once and its verdict is used."""
        from hermes_cli import goal_verifier, goals
        from hermes_cli.goals import GoalManager

        _write_config(hermes_home, "goals:\n  judge:\n    mode: verifier\n")

        mgr = GoalManager(session_id="verifier-fallback", default_max_turns=5)
        mgr.set("ship the thing")

        with patch.object(goal_verifier, "run_verifier", return_value=None) as run_verifier, patch.object(
            goals, "judge_goal", return_value=("done", "llm says so", False, None, False)
        ) as judge_goal:
            decision = mgr.evaluate_after_turn("done boss")

        assert run_verifier.call_count == 1
        assert judge_goal.call_count == 1
        assert decision["verdict"] == "done"
        assert decision["reason"] == "llm says so"
        assert mgr.state.status == "done"

    def test_default_mode_never_calls_verifier(self, hermes_home):
        """No config key: the verifier is not reached at all."""
        from hermes_cli import goal_verifier, goals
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

        assert run_verifier.call_count == 0
        assert judge_goal.call_count == 1
        assert decision["verdict"] == "continue"


class TestConfigDefault:
    def test_goals_judge_mode_default_is_declared(self, hermes_home):
        from hermes_cli.config_defaults import DEFAULT_CONFIG

        assert DEFAULT_CONFIG["goals"]["judge"]["mode"] == "llm"
