"""Model-facing goal_claim tool (opt-in goals.agent_tools).

The patch adds ``goal_claim(goal_id, claim)`` to tools/goal_tools.py. The tests show:
 - a claim without evidence (summary only) is refused and the judge is not called;
 - a claim with a failed check is refused and the judge is not called;
 - a claim with evidence makes exactly one judge call with the claim text, and a done verdict
   marks the item done;
 - a rejected verdict stores the reason on the item and in GoalManager.next_continuation_prompt().
Each test uses its own temp HERMES_HOME; nothing is written to ~/.hermes.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

DONE = ("done", "the judge confirmed it", False, None, False)
REJECTED = ("continue", "the file is empty", False, None, False)

CONTINUE = ("continue", "the check still fails", False, None, False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    from hermes_cli import goals

    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _config(home, *, agent_tools: bool = True, multi: bool = True) -> None:
    (home / "config.yaml").write_text(
        json.dumps({"goals": {"agent_tools": agent_tools, "multi": multi}}), encoding="utf-8")


def _dispatch(name: str, args: dict, session_id: str) -> str:
    import tools.goal_tools  # noqa: F401
    from tools.registry import registry

    return registry.dispatch(name, args, session_id=session_id)


def _setup(home, session_id: str) -> None:
    _config(home)
    _dispatch("goal_set", {"goals": [
        {"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"}]}, session_id)


class TestGoalClaimTool:
    def test_a_claim_without_evidence_is_refused_and_the_judge_is_not_called(self, home):
        _setup(home, "s-gc-1")
        with patch("hermes_cli.goals.judge_goal") as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": {
                "summary": "I wrote the changelog"}}, "s-gc-1")

        assert "claim rejected" in result
        judge.assert_not_called()

    def test_a_claim_with_a_failed_check_is_refused(self, home):
        _setup(home, "s-gc-2")
        with patch("hermes_cli.goals.judge_goal") as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": {
                "summary": "I wrote it",
                "checks": [{"command": "test -s CHANGELOG.md", "result": "failed",
                            "exitCode": 1}]}}, "s-gc-2")

        assert "claim rejected" in result
        judge.assert_not_called()

    def test_a_claim_with_evidence_judges_with_the_claim_text_and_marks_done(self, home):
        from hermes_cli import goals

        _setup(home, "s-gc-3")
        claim = {"summary": "wrote it", "checks": [{"command": "test -s CHANGELOG.md",
                                                   "result": "passed", "exitCode": 0}]}
        with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]) as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": claim}, "s-gc-3")

        assert judge.call_count == 1
        assert "CHANGELOG.md" in str(judge.call_args.args[1]) or "wrote it" in str(judge.call_args.args[1])
        assert "confirmed" in result
        item = goals.GoalManager(session_id="s-gc-3").item("a")
        assert item.status == "done"

    def test_a_rejected_verdict_stores_the_reason_on_the_item_and_the_prompt(self, home):
        from hermes_cli import goals

        _setup(home, "s-gc-4")
        claim = {"summary": "wrote it", "checks": [{"command": "test -s CHANGELOG.md",
                                                   "result": "passed", "exitCode": 0}]}
        with patch("hermes_cli.goals.judge_goal", side_effect=[REJECTED]) as judge:
            result = _dispatch("goal_claim", {"goal_id": "a", "claim": claim}, "s-gc-4")

        assert "not confirmed" in result
        assert "the file is empty" in result
        item = goals.GoalManager(session_id="s-gc-4").item("a")
        assert item.status == "open"
        assert item.last_reason == "the file is empty"
        prompt = goals.GoalManager(session_id="s-gc-4").next_continuation_prompt()
        assert "the file is empty" in (prompt or "")

    def test_the_judge_receives_the_claim_text_as_the_response(self, home):
        _setup(home, "s-gc-5")
        claim = {"summary": "added 12 lines", "checks": [{"command": "wc -l CHANGELOG.md",
                                                         "result": "passed", "exitCode": 0}]}
        with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]) as judge:
            _dispatch("goal_claim", {"goal_id": "a", "claim": claim}, "s-gc-5")

        # second positional arg is the last_response the judge evaluates.
        judged_text = judge.call_args.args[1]
        assert "added 12 lines" in judged_text
        assert "wc -l CHANGELOG.md" in judged_text
        assert "passed" in judged_text
