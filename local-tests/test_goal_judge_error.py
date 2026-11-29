"""Judge failures pause the goal loop when goals.judge.on_error is pause."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hermes_cli import goals

TRANSPORT_FAIL = ("continue", "judge error: TimeoutError", False, None, True)
PARSE_FAIL = ("continue", "judge reply was not JSON", True, None, False)
GOOD = ("continue", "not yet", False, None, False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _evaluate(home, judge_cfg, results):
    cfg = {"goals": {"judge": judge_cfg}} if judge_cfg is not None else {}
    (home / "config.yaml").write_text(json.dumps(cfg))
    mgr = goals.GoalManager(session_id="s-judge-error", default_max_turns=20)
    mgr.set("finish the task")
    decisions = []
    with patch("hermes_cli.goals.judge_goal", side_effect=list(results)):
        for _ in results:
            decisions.append(mgr.evaluate_after_turn("x"))
    return mgr, decisions


def test_default_transport_failures_keep_going(home):
    mgr, decisions = _evaluate(home, None, [TRANSPORT_FAIL] * 3)
    assert all(d["should_continue"] for d in decisions)
    assert mgr.state.status == "active"


def test_pause_after_max_errors_never_done(home):
    judge = {"on_error": "pause", "max_errors": 3}
    mgr, decisions = _evaluate(home, judge, [TRANSPORT_FAIL] * 3)
    assert decisions[0]["should_continue"] and decisions[1]["should_continue"]
    assert decisions[-1]["should_continue"] is False
    assert decisions[-1]["status"] == "paused"
    assert mgr.state.status == "paused"
    assert mgr.state.status != "done"
    assert decisions[-1]["reason"] == TRANSPORT_FAIL[1]


def test_good_verdict_resets_failure_count(home):
    judge = {"on_error": "pause", "max_errors": 3}
    mgr, _ = _evaluate(home, judge, [TRANSPORT_FAIL, TRANSPORT_FAIL, GOOD, TRANSPORT_FAIL, TRANSPORT_FAIL])
    assert mgr.state.status == "active"


def test_parse_and_transport_failures_count_together(home):
    judge = {"on_error": "pause", "max_errors": 3}
    mgr, decisions = _evaluate(home, judge, [PARSE_FAIL, PARSE_FAIL, TRANSPORT_FAIL])
    assert decisions[-1]["status"] == "paused"
    assert mgr.state.status == "paused"
