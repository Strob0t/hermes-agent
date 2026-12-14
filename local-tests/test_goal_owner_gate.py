# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""goals.owner_gate: a new goal waits for an owner "go", and each other owner message pauses it.

Manager level. Off (the default) the goal kicks off on /goal as before and the loop continues
without any owner message.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli import goal_command

from hermes_cli.goals import manager as goals

CONTINUE = ("continue", "the report file is still missing", False, None, False)


class _HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)


def _config(home, **goals_cfg) -> None:
    (home / "config.yaml").write_text(json.dumps({"goals": goals_cfg}), encoding="utf-8")


def _manager(home, session_id: str, *, gate: bool, **extra) -> goals.GoalManager:
    _config(home, owner_gate=gate, **extra)
    return goals.GoalManager(session_id=session_id, default_max_turns=20)


def _evaluate(mgr, response: str = "I started on it.", verdict=CONTINUE):
    with patch.object(goals, "judge_goal", side_effect=[verdict]) as judge:
        decision = mgr.evaluate_after_turn(response)
    return decision, judge


def _dispatch(mgr, arg: str):
    return goal_command.dispatch_goal_command(
        mgr, arg, authorize_gate=lambda: "gates are not part of this test")


class TestGateOn(_HomeCase):
    def test_a_new_goal_waits_for_the_go(self):
        mgr = _manager(self.home, "s-gate-new", gate=True)

        state = mgr.set("write the report")

        assert state.awaiting_go is True
        assert state.status == "paused"
        assert state.paused_reason == goals.AWAITING_GO_REASON
        assert mgr.is_active() is False

    def test_no_continuation_before_the_go(self):
        mgr = _manager(self.home, "s-gate-noloop", gate=True)
        mgr.set("write the report")

        with patch.object(goals, "judge_goal", side_effect=AssertionError("judge must not run")):
            decision = mgr.evaluate_after_turn("I started on it.")

        assert decision["should_continue"] is False
        assert decision["continuation_prompt"] is None
        assert decision["verdict"] == "owner_gate"
        # The gate must not spend the budget the owner has not released yet.
        assert mgr.state.turns_used == 0

    def test_go_activates_the_goal_and_the_loop_continues(self):
        mgr = _manager(self.home, "s-gate-go", gate=True)
        mgr.set("write the report")

        assert mgr.on_owner_message("looks right, go") == "go"
        assert mgr.state.awaiting_go is False
        assert mgr.state.status == "active"

        decision, judge = _evaluate(mgr)

        assert judge.call_count == 1
        assert decision["should_continue"] is True
        assert "Continuing toward your standing goal" in decision["continuation_prompt"]

    def test_go_keeps_the_turn_budget(self):
        mgr = _manager(self.home, "s-gate-budget", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")
        _evaluate(mgr)
        assert mgr.state.turns_used == 1

        mgr.on_owner_message("one more thing to check")
        assert mgr.on_owner_message("go") == "go"

        assert mgr.state.turns_used == 1

    def test_any_other_owner_message_pauses_the_loop(self):
        mgr = _manager(self.home, "s-gate-pause", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")

        assert mgr.on_owner_message("please also check X") == "paused"

        assert mgr.state.status == "paused"
        assert mgr.state.paused_reason == goals.PAUSED_BY_OWNER_MESSAGE

    def test_no_continuation_while_paused_by_an_owner_message(self):
        mgr = _manager(self.home, "s-gate-paused-eval", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")
        mgr.on_owner_message("please also check X")

        with patch.object(goals, "judge_goal", side_effect=AssertionError("judge must not run")):
            decision = mgr.evaluate_after_turn("here is what I found about X")

        assert decision["should_continue"] is False
        assert decision["continuation_prompt"] is None
        assert decision["verdict"] == "owner_gate"

    def test_a_go_after_a_pause_restarts_the_loop(self):
        mgr = _manager(self.home, "s-gate-repause", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")
        mgr.on_owner_message("please also check X")

        assert mgr.on_owner_message("thanks, go") == "go"

        decision, _judge = _evaluate(mgr)
        assert decision["should_continue"] is True

    def test_a_goal_continuation_never_pauses_the_loop(self):
        mgr = _manager(self.home, "s-gate-continuation", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")
        prompt = mgr.next_continuation_prompt()
        assert prompt

        assert mgr.on_owner_message(prompt) is None

        assert mgr.state.status == "active"
        assert mgr.state.paused_reason is None

    def test_every_continuation_template_is_recognized(self):
        _config(self.home, owner_gate=True)
        for template in (goals.CONTINUATION_PROMPT_TEMPLATE,
                         goals.CONTINUATION_PROMPT_WITH_CONTRACT_TEMPLATE,
                         goals.CONTINUATION_PROMPT_WITH_ITEMS_TEMPLATE,
                         goals.CONTINUATION_PROMPT_WITH_SUBGOALS_TEMPLATE):
            text = template.split("\n", 1)[0] + "\nGoal: write the report"
            assert goals.is_goal_continuation(text) is True
        assert goals.is_goal_continuation(goals.GOAL_ALREADY_SEEN_KICK) is True
        assert goals.is_goal_continuation("go ahead and write the report") is False

    def test_the_go_word_must_be_a_whole_word(self):
        """"golang" and "good" hold no go: the gate stays armed."""
        mgr = _manager(self.home, "s-gate-word", gate=True)
        mgr.set("write the report")

        assert mgr.on_owner_message("the good news is the golang part compiles") is None

        assert mgr.state.awaiting_go is True
        assert mgr.state.status == "paused"

    def test_a_non_go_message_pauses_only_a_running_loop(self):
        """While the gate is armed nothing changes; once the loop runs the message pauses it."""
        mgr = _manager(self.home, "s-gate-word-active", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")

        assert mgr.on_owner_message("the golang part compiles") == "paused"

        assert mgr.state.paused_reason == goals.PAUSED_BY_OWNER_MESSAGE

    def test_goal_command_set_starts_no_turn(self):
        mgr = _manager(self.home, "s-gate-cmd", gate=True)

        result = _dispatch(mgr, "write the report")

        assert result.kickoff is False
        assert result.prompt is None
        assert "go" in result.output
        assert goals.AWAITING_GO_OUTPUT in result.output

    def test_status_line_names_the_gate(self):
        mgr = _manager(self.home, "s-gate-status", gate=True)
        mgr.set("write the report")

        assert "waiting for your 'go'" in mgr.status_line()

    def test_resume_releases_the_gate(self):
        mgr = _manager(self.home, "s-gate-resume", gate=True)
        mgr.set("write the report")

        mgr.resume()

        assert mgr.state.awaiting_go is False
        assert mgr.state.status == "active"
        decision, _judge = _evaluate(mgr)
        assert decision["should_continue"] is True

    def test_a_changed_goal_list_needs_a_new_go(self):
        mgr = _manager(self.home, "s-gate-items", gate=True, multi=True)
        mgr.set("ship the release")
        mgr.on_owner_message("go")
        assert mgr.state.status == "active"

        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")

        assert mgr.state.awaiting_go is True
        assert mgr.state.status == "paused"

    def test_a_done_goal_is_not_reopened_by_a_go(self):
        mgr = _manager(self.home, "s-gate-done", gate=True)
        mgr.set("write the report")
        mgr.on_owner_message("go")
        with patch.object(goals, "judge_goal", side_effect=[("done", "report exists", False, None, False)]):
            mgr.evaluate_after_turn("the report is written")
        assert mgr.state.status == "done"

        assert mgr.on_owner_message("go") is None

        assert mgr.state.status == "done"

    def test_awaiting_go_survives_a_reload(self):
        mgr = _manager(self.home, "s-gate-reload", gate=True)
        mgr.set("write the report")

        reloaded = goals.load_goal("s-gate-reload")

        assert reloaded.awaiting_go is True
        assert reloaded.status == "paused"


class TestGateOff(_HomeCase):
    def test_a_new_goal_is_active_at_once(self):
        mgr = _manager(self.home, "s-nogate-new", gate=False)

        state = mgr.set("write the report")

        assert state.awaiting_go is False
        assert state.status == "active"
        assert state.paused_reason is None
        assert mgr.is_active() is True

    def test_the_loop_continues_without_any_owner_message(self):
        mgr = _manager(self.home, "s-nogate-loop", gate=False)
        mgr.set("write the report")

        decision, judge = _evaluate(mgr)

        assert judge.call_count == 1
        assert decision["should_continue"] is True
        assert "Continuing toward your standing goal" in decision["continuation_prompt"]
        assert mgr.state.turns_used == 1

    def test_goal_command_set_kicks_off(self):
        mgr = _manager(self.home, "s-nogate-cmd", gate=False)

        result = _dispatch(mgr, "write the report")

        assert result.kickoff is True
        assert result.prompt == "write the report"
        assert goals.AWAITING_GO_OUTPUT not in result.output

    def test_an_added_item_keeps_the_goal_active(self):
        mgr = _manager(self.home, "s-nogate-items", gate=False, multi=True)
        mgr.set("ship the release")

        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")

        assert mgr.state.awaiting_go is False
        assert mgr.state.status == "active"

    def test_the_gate_helper_reports_off(self):
        _config(self.home, owner_gate=False)
        assert goals.owner_gate_enabled() is False

    def test_an_owner_message_is_not_needed_and_changes_nothing(self):
        """Gate off, the old behavior: nothing calls on_owner_message, and the state is untouched
        even if something does."""
        mgr = _manager(self.home, "s-nogate-owner", gate=False)
        mgr.set("write the report")

        mgr.on_owner_message("please also check X")

        # pause() still works (that is /goal pause), but the gate never arms the awaiting flag.
        assert mgr.state.awaiting_go is False
