"""Several goal items per session, each judged against its own check (opt-in goals.multi)."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hermes_cli import goals

DONE = ("done", "the check passed", False, None, False)
CONTINUE = ("continue", "the check still fails", False, None, False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _config(home, multi: bool) -> None:
    (home / "config.yaml").write_text(json.dumps({"goals": {"multi": multi}}), encoding="utf-8")


def _manager(home, multi: bool, session_id: str) -> goals.GoalManager:
    _config(home, multi)
    mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
    mgr.set("ship the release")
    mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
    mgr.add_item("b", "tag the release", "git tag | grep v1")
    return mgr


def test_one_judge_call_per_open_item(home):
    """Item a done, item b continue: a is done, b stays open, the loop continues, 2 judge calls."""
    mgr = _manager(home, True, "s-multi-1")

    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE, CONTINUE]) as judge:
        decision = mgr.evaluate_after_turn("I wrote the changelog.")

    assert judge.call_count == 2
    assert mgr.item("a").status == "done"
    assert mgr.item("a").last_verdict == "done"
    assert mgr.item("b").status == "open"
    assert decision["should_continue"] is True
    assert mgr.state.status == "active"


def test_done_item_is_not_judged_again(home):
    """The next turn judges only the still-open item."""
    mgr = _manager(home, True, "s-multi-2")

    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE, CONTINUE]):
        mgr.evaluate_after_turn("I wrote the changelog.")
    with patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
        decision = mgr.evaluate_after_turn("Still working on the tag.")

    assert judge.call_count == 1
    assert judge.call_args.args[0].startswith("tag the release")
    assert decision["should_continue"] is True
    assert "b" in decision["message"]


def test_goal_done_only_when_no_item_is_open(home):
    mgr = _manager(home, True, "s-multi-3")

    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE, CONTINUE]):
        assert mgr.evaluate_after_turn("one done")["status"] == "active"
    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]):
        decision = mgr.evaluate_after_turn("the other one too")

    assert decision["status"] == "done"
    assert decision["verdict"] == "done"
    assert mgr.state.status == "done"


def test_continuation_prompt_names_the_open_items(home):
    mgr = _manager(home, True, "s-multi-4")

    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE, CONTINUE]):
        decision = mgr.evaluate_after_turn("I wrote the changelog.")

    prompt = decision["continuation_prompt"]
    assert "b: tag the release" in prompt
    assert "the check still fails" in prompt
    assert "write the changelog" not in prompt


def test_one_turn_of_budget_per_evaluation_not_per_item(home):
    mgr = _manager(home, True, "s-multi-5")

    with patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE, CONTINUE]):
        mgr.evaluate_after_turn("nothing finished")

    assert mgr.state.turns_used == 1


def test_blocked_item_pauses_the_goal(home):
    mgr = _manager(home, True, "s-multi-6")
    blocked = ("blocked", "the tag needs a signing key", False, None, False)

    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE, blocked]):
        decision = mgr.evaluate_after_turn("one done, one impossible")

    assert decision["status"] == "paused"
    assert mgr.state.status == "paused"
    assert mgr.item("b").status == "blocked"
    assert "b" in decision["message"]


def test_items_round_trip_through_state_meta(home):
    mgr = _manager(home, True, "s-multi-7")
    reloaded = goals.GoalManager(session_id="s-multi-7", default_max_turns=20)

    assert [i.id for i in reloaded.state.items] == ["a", "b"]
    assert reloaded.item("b").check == "git tag | grep v1"


def test_state_without_items_loads_unchanged(home):
    """An old state_meta row has no items key at all."""
    raw = json.dumps({"goal": "old goal", "status": "active", "max_turns": 20})

    state = goals.GoalState.from_json(raw)

    assert state.items == []
    assert state.goal == "old goal"


class TestMultiOff:
    def test_items_are_ignored_and_the_session_goal_is_judged_once(self, home):
        """Default off: one judge call with the session goal, the old single-goal behavior."""
        mgr = _manager(home, True, "s-multi-off")
        _config(home, False)

        with patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
            decision = mgr.evaluate_after_turn("some progress")

        assert judge.call_count == 1
        assert judge.call_args.args[0] == "ship the release"
        assert mgr.item("a").status == "open"
        assert decision["should_continue"] is True

    def test_done_verdict_completes_the_goal_despite_open_items(self, home):
        mgr = _manager(home, True, "s-multi-off-2")
        _config(home, False)

        with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]):
            decision = mgr.evaluate_after_turn("all shipped")

        assert decision["status"] == "done"
        assert mgr.state.status == "done"

    def test_continuation_prompt_does_not_mention_items(self, home):
        mgr = _manager(home, True, "s-multi-off-3")
        _config(home, False)

        prompt = mgr.next_continuation_prompt()

        assert "ship the release" in prompt
        assert "tag the release" not in prompt


class TestItemCommand:
    def _dispatch(self, mgr, arg):
        from hermes_cli import goal_command

        return goal_command.dispatch_goal_command(mgr, arg, authorize_gate=lambda: None)

    def test_add_list_and_remove(self, home):
        _config(home, True)
        mgr = goals.GoalManager(session_id="s-multi-cmd", default_max_turns=20)
        mgr.set("ship the release")

        added = self._dispatch(mgr, "item add a write the changelog -- check: test -s CHANGELOG.md")
        listed = self._dispatch(mgr, "items")
        removed = self._dispatch(mgr, "item rm a")

        assert added.error is False
        assert "test -s CHANGELOG.md" in added.output
        assert "a: write the changelog" in listed.output
        assert "removed" in removed.output
        assert mgr.item("a") is None

    def test_unknown_id_is_an_error_not_a_crash(self, home):
        _config(home, True)
        mgr = goals.GoalManager(session_id="s-multi-cmd-2", default_max_turns=20)
        mgr.set("ship the release")

        result = self._dispatch(mgr, "item rm nope")

        assert result.error is True
        assert "nope" in result.output

    def test_multi_off_treats_item_as_goal_text(self, home):
        _config(home, False)
        mgr = goals.GoalManager(session_id="s-multi-cmd-3", default_max_turns=20)
        mgr.set("ship the release")

        from hermes_cli import goal_command

        assert goal_command.is_goal_control("items") is False
        result = self._dispatch(mgr, "items")

        assert result.error is False
        assert mgr.state.goal == "items"
