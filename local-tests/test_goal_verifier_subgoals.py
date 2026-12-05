"""goals.judge.verifier_subgoals: /subgoal criteria reach the verifier child's prompt when on."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hermes_cli import goal_verifier, goals

SUB = "the file out.txt must end with a newline"
OK = ("done", "ok", False, None, False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _contract_text_sent(home, **judge_keys) -> str:
    judge = {"mode": "verifier", **judge_keys}
    (home / "config.yaml").write_text(json.dumps({"goals": {"judge": judge}}), encoding="utf-8")
    mgr = goals.GoalManager(session_id="vs")
    with patch.object(goal_verifier, "run_verifier", return_value=OK) as run:
        mgr._judge_target("write the file", "done it", subgoals=[SUB])
    return run.call_args.kwargs["contract_text"]


def test_default_keeps_subgoals_out_of_the_verifier(home):
    assert SUB not in _contract_text_sent(home)


def test_opt_in_hands_subgoals_to_the_verifier(home):
    assert SUB in _contract_text_sent(home, verifier_subgoals=True)


def test_opt_in_without_subgoals_sends_no_criteria(home):
    (home / "config.yaml").write_text(
        json.dumps({"goals": {"judge": {"mode": "verifier", "verifier_subgoals": True}}}), encoding="utf-8")
    mgr = goals.GoalManager(session_id="vs2")
    with patch.object(goal_verifier, "run_verifier", return_value=OK) as run:
        mgr._judge_target("write the file", "done it")

    assert run.call_args.kwargs["contract_text"] == ""
