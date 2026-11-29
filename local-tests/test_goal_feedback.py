"""Relay of the judge's continue reason: off by default, on with goals.relay_judge_feedback."""
import os
import tempfile
from unittest.mock import patch

import pytest

from hermes_cli import goals

REASON = "the regression test for the empty-input case is still missing"


@pytest.fixture()
def home(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="goal-feedback-") as tmp:
        monkeypatch.setenv("HERMES_HOME", tmp)
        goals._DB_CACHE.clear()
        yield tmp
        goals._DB_CACHE.clear()


def _enable_relay(home):
    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as fh:
        fh.write("goals:\n  relay_judge_feedback: true\n")


def _turn(session, reason, *, transport_failed=False):
    mgr = goals.GoalManager(session_id=session, default_max_turns=5)
    mgr.set("port the feature")
    verdict = ("continue", reason, False, None, transport_failed)
    with patch.object(goals, "judge_goal", return_value=verdict):
        return mgr.evaluate_after_turn("work in progress")


def test_default_does_not_relay(home):
    decision = _turn("fb-off", REASON)
    assert decision["should_continue"] is True
    assert REASON not in decision["continuation_prompt"]


def test_opt_in_relays_reason_and_persists(home):
    _enable_relay(home)
    decision = _turn("fb-on", REASON)
    assert decision["should_continue"] is True
    assert REASON in decision["continuation_prompt"]
    assert goals.load_goal("fb-on").last_judge_reason == REASON


def test_opt_in_skips_judge_failures(home):
    _enable_relay(home)
    decision = _turn("fb-err", "judge error: TimeoutError", transport_failed=True)
    assert "judge error" not in decision["continuation_prompt"]
    decision = _turn("fb-placeholder", "auxiliary client unavailable")
    assert "auxiliary client unavailable" not in decision["continuation_prompt"]
