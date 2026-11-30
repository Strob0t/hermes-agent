"""A verifier that cannot run never falls back to the llm judge (goals.judge.verifier_fallback)."""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import pytest

from hermes_cli import goals

CONTINUE = ("continue", "not yet", False, None, False)
DONE = ("done", "verifier: the file exists", False, None, False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _config(home, judge: dict) -> None:
    (home / "config.yaml").write_text(json.dumps({"goals": {"judge": judge}}), encoding="utf-8")


def _manager(home, judge: dict, session_id: str) -> goals.GoalManager:
    _config(home, judge)
    mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
    mgr.set("create /tmp/report.txt")
    return mgr


class TestFailClosed:
    """verifier mode + verifier_fallback none: the llm judge is never asked."""

    def test_no_llm_judge_call_and_the_verdict_is_not_done(self, home):
        mgr = _manager(home, {"mode": "verifier", "verifier_fallback": "none"}, "s-fc-1")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None) as verifier, \
                patch("hermes_cli.goals.judge_goal") as judge:
            decision = mgr.evaluate_after_turn("I created the file, trust me.")

        judge.assert_not_called()
        assert verifier.call_count == 1
        assert decision["verdict"] != "done"
        assert decision["verdict"] == "continue"
        assert decision["should_continue"] is True
        assert mgr.state.status != "done"

    def test_it_counts_as_a_judge_failure(self, home):
        mgr = _manager(home, {"mode": "verifier", "verifier_fallback": "none"}, "s-fc-2")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.judge_goal"):
            mgr.evaluate_after_turn("claim 1")

        assert mgr.state.consecutive_judge_failures == 1
        assert mgr.state.consecutive_transport_failures == 1
        assert mgr.state.consecutive_parse_failures == 0

    def test_pause_after_max_errors(self, home):
        judge_cfg = {"mode": "verifier", "verifier_fallback": "none",
                     "on_error": "pause", "max_errors": 2}
        mgr = _manager(home, judge_cfg, "s-fc-3")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.judge_goal") as judge:
            first = mgr.evaluate_after_turn("claim 1")
            second = mgr.evaluate_after_turn("claim 2")

        judge.assert_not_called()
        assert first["should_continue"] is True
        assert second["should_continue"] is False
        assert second["status"] == "paused"
        assert mgr.state.status == "paused"
        assert mgr.state.status != "done"

    def test_a_real_verifier_verdict_still_decides(self, home):
        mgr = _manager(home, {"mode": "verifier", "verifier_fallback": "none"}, "s-fc-4")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=DONE), \
                patch("hermes_cli.goals.judge_goal") as judge:
            decision = mgr.evaluate_after_turn("I created the file.")

        judge.assert_not_called()
        assert decision["status"] == "done"
        assert mgr.state.status == "done"

    def test_a_good_verifier_turn_resets_the_failure_count(self, home):
        mgr = _manager(home, {"mode": "verifier", "verifier_fallback": "none"}, "s-fc-5")

        with patch("hermes_cli.goal_verifier.run_verifier", side_effect=[None, CONTINUE]), \
                patch("hermes_cli.goals.judge_goal"):
            mgr.evaluate_after_turn("claim 1")
            mgr.evaluate_after_turn("claim 2")

        assert mgr.state.consecutive_judge_failures == 0

    def test_it_logs_the_fail_closed_line_at_info(self, home, caplog):
        mgr = _manager(home, {"mode": "verifier", "verifier_fallback": "none"}, "s-fc-6")

        with caplog.at_level(logging.INFO, logger="hermes_cli.goals"), \
                patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.judge_goal"):
            mgr.evaluate_after_turn("claim 1")

        assert "goal verifier: unavailable, fail-closed (no llm fallback)" in caplog.text


class TestDefaultFallback:
    def test_default_falls_back_to_the_llm_judge(self, home):
        mgr = _manager(home, {"mode": "verifier"}, "s-fc-default")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("I created the file.")

        judge.assert_called_once()
        assert decision["should_continue"] is True
        assert mgr.state.consecutive_judge_failures == 0

    def test_explicit_llm_falls_back_as_before(self, home):
        mgr = _manager(home, {"mode": "verifier", "verifier_fallback": "llm"}, "s-fc-llm")

        with patch("hermes_cli.goal_verifier.run_verifier", return_value=None), \
                patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("I created the file.")

        judge.assert_called_once()

    def test_llm_mode_never_asks_the_verifier(self, home):
        mgr = _manager(home, {"verifier_fallback": "none"}, "s-fc-llm-mode")

        with patch("hermes_cli.goal_verifier.run_verifier") as verifier, \
                patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("I created the file.")

        verifier.assert_not_called()
        judge.assert_called_once()


class TestFallbackSetting:
    def test_defaults_to_llm(self, home):
        from hermes_cli import goal_verifier

        _config(home, {"mode": "verifier"})

        assert goal_verifier.verifier_fallback() == "llm"

    def test_none_is_read(self, home):
        from hermes_cli import goal_verifier

        _config(home, {"mode": "verifier", "verifier_fallback": "NONE"})

        assert goal_verifier.verifier_fallback() == "none"

    def test_garbage_falls_back_to_llm(self, home):
        from hermes_cli import goal_verifier

        _config(home, {"mode": "verifier", "verifier_fallback": 42})

        assert goal_verifier.verifier_fallback() == "llm"
