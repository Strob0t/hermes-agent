"""A judge-confirmed goal item stays done on resume and on a new session goal (goals.multi)."""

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


def _confirmed(home, session_id: str) -> goals.GoalManager:
    """A session goal with item a judge-confirmed done and item b still open."""
    _config(home, True)
    mgr = goals.GoalManager(session_id=session_id, default_max_turns=20)
    mgr.set("ship the release")
    mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
    mgr.add_item("b", "tag the release", "git tag | grep v1")
    with patch("hermes_cli.goals.judge_goal", side_effect=[DONE, CONTINUE]):
        mgr.evaluate_after_turn("I wrote the changelog.")
    assert mgr.item("a").status == "done"
    return mgr


class TestResume:
    def test_resume_does_not_reopen_a_done_item(self, home):
        mgr = _confirmed(home, "s-sticky-1")
        mgr.pause("user-paused")

        mgr.resume()

        assert mgr.item("a").status == "done"
        assert mgr.item("a").last_verdict == "done"
        assert mgr.item("b").status == "open"
        assert mgr.state.status == "active"

    def test_resume_does_not_re_judge_a_done_item(self, home):
        mgr = _confirmed(home, "s-sticky-2")
        mgr.pause("user-paused")
        mgr.resume()

        with patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("still on the tag")

        assert judge.call_count == 1
        assert judge.call_args.args[0].startswith("tag the release")

    def test_fully_done_goal_stays_done_on_resume(self, home):
        mgr = _confirmed(home, "s-sticky-3")
        with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]):
            mgr.evaluate_after_turn("tagged it too")
        assert mgr.state.status == "done"

        state = mgr.resume()

        assert state.status == "done"
        assert mgr.state.status == "done"
        assert all(i.status == "done" for i in mgr.state.items)

    def test_resume_command_reports_the_goal_stays_done(self, home):
        from hermes_cli import goal_command

        mgr = _confirmed(home, "s-sticky-4")
        with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]):
            mgr.evaluate_after_turn("tagged it too")

        result = goal_command.dispatch_goal_command(mgr, "resume", authorize_gate=lambda: None)

        assert "stays done" in result.output
        assert result.prompt is None
        assert mgr.state.status == "done"

    def test_paused_goal_with_an_open_item_still_resumes(self, home):
        mgr = _confirmed(home, "s-sticky-5")
        mgr.pause("user-paused")

        state = mgr.resume()

        assert state.status == "active"
        assert state.paused_reason is None


class TestNewSessionGoal:
    def test_set_keeps_the_done_items_done(self, home):
        mgr = _confirmed(home, "s-sticky-6")

        mgr.set("ship the hotfix")

        assert mgr.state.goal == "ship the hotfix"
        assert mgr.item("a").status == "done"
        assert mgr.item("a").last_verdict == "done"

    def test_set_drops_the_open_items_of_the_replaced_goal(self, home):
        mgr = _confirmed(home, "s-sticky-7")

        mgr.set("ship the hotfix")

        assert mgr.item("b") is None
        assert [i.id for i in mgr.state.items] == ["a"]

    def test_a_done_item_is_not_judged_again_under_the_new_goal(self, home):
        mgr = _confirmed(home, "s-sticky-8")
        mgr.set("ship the hotfix")
        mgr.add_item("c", "bump the version", "grep 1.0.1 pyproject.toml")

        with patch("hermes_cli.goals.judge_goal", side_effect=[CONTINUE]) as judge:
            mgr.evaluate_after_turn("working on the version")

        assert judge.call_count == 1
        assert judge.call_args.args[0].startswith("bump the version")


class TestAddItemRefusal:
    def test_adding_a_done_id_again_is_refused(self, home):
        mgr = _confirmed(home, "s-sticky-9")

        with pytest.raises(ValueError) as excinfo:
            mgr.add_item("a", "write the changelog again", "test -s CHANGELOG.md")

        assert "a" in str(excinfo.value)
        assert "done" in str(excinfo.value)
        assert mgr.item("a").status == "done"
        assert mgr.item("a").text == "write the changelog"

    def test_the_refusal_survives_a_new_session_goal(self, home):
        mgr = _confirmed(home, "s-sticky-10")
        mgr.set("ship the hotfix")

        with pytest.raises(ValueError):
            mgr.add_item("a", "write the changelog again")

    def test_an_open_id_is_refused_as_a_plain_duplicate(self, home):
        mgr = _confirmed(home, "s-sticky-11")

        with pytest.raises(ValueError) as excinfo:
            mgr.add_item("b", "tag it differently")

        assert "already exists" in str(excinfo.value)


class TestMultiOff:
    def test_resume_of_a_done_goal_sets_it_active_as_before(self, home):
        mgr = _confirmed(home, "s-sticky-off")
        with patch("hermes_cli.goals.judge_goal", side_effect=[DONE]):
            mgr.evaluate_after_turn("tagged it too")
        assert mgr.state.status == "done"
        _config(home, False)

        state = mgr.resume()

        assert state.status == "active"
        assert state.turns_used == 0

    def test_resume_of_a_done_single_goal_sets_it_active(self, home):
        _config(home, False)
        mgr = goals.GoalManager(session_id="s-sticky-off-2", default_max_turns=20)
        mgr.set("ship the release")
        mgr.mark_done("all shipped")

        state = mgr.resume()

        assert state.status == "active"

    def test_set_does_not_carry_items(self, home):
        mgr = _confirmed(home, "s-sticky-off-3")
        _config(home, False)

        mgr.set("ship the hotfix")

        assert mgr.state.items == []
