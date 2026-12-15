# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""goals.limits: the loop pauses on idle continuations and on a stalled judge reason.

``idle_pause_after`` counts turns that made no tool call, ``stall_pause_after`` counts how often the
judge named the same obstacle in a row. Both keys default to 0 and then never pause, which is the
behaviour every other goal test pins.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

SID = "goal-limits"
GOAL = "write the report"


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


def _config(home, **limits) -> None:
    (home / "config.yaml").write_text(
        json.dumps({"goals": {"limits": limits}}), encoding="utf-8")


def _manager(home, **limits) -> goals.GoalManager:
    _config(home, **limits)
    mgr = goals.GoalManager(session_id=SID, default_max_turns=100)
    mgr.set(GOAL)
    return mgr


def _judge(reason: str):
    """Patch the judge to one ``continue`` verdict with *reason*."""
    return patch.object(
        goals.GoalManager, "_judge_target",
        return_value=("continue", reason, False, None, False))


# ── idle: continuations without a tool call ───────────────────────────


class TestIdlePause(_HomeCase):
    def test_three_idle_turns_pause_at_the_third(self):
        mgr = _manager(self.home, idle_pause_after=3)
        with _judge("no file was written yet"):
            first = mgr.evaluate_after_turn("I will start now.", tool_calls=0)
            second = mgr.evaluate_after_turn("Still planning.", tool_calls=0)
            third = mgr.evaluate_after_turn("Let me think again.", tool_calls=0)

        assert first["should_continue"] is True
        assert second["should_continue"] is True
        assert third["should_continue"] is False
        assert third["status"] == "paused"
        assert third["continuation_prompt"] is None
        assert mgr.state.paused_reason == "idle: 3 continuations without a tool call"
        assert goals.load_goal(SID).status == "paused"

    def test_a_tool_call_resets_the_counter(self):
        mgr = _manager(self.home, idle_pause_after=3)
        with _judge("the report is not complete"):
            mgr.evaluate_after_turn("thinking", tool_calls=0)
            mgr.evaluate_after_turn("thinking", tool_calls=0)
            worked = mgr.evaluate_after_turn("I wrote the file.", tool_calls=1)
            after = mgr.evaluate_after_turn("thinking", tool_calls=0)

        assert worked["should_continue"] is True
        assert mgr.state.idle_turns == 1
        assert after["should_continue"] is True
        assert mgr.state.status == "active"

    def test_an_unknown_count_never_counts_as_idle(self):
        """None is the default: a caller that cannot prove the count leaves the limit inert."""
        mgr = _manager(self.home, idle_pause_after=3)
        with _judge("the report is not complete"):
            for _ in range(10):
                decision = mgr.evaluate_after_turn("thinking", tool_calls=None)

        assert decision["should_continue"] is True
        assert mgr.state.idle_turns == 0
        assert mgr.state.status == "active"

    def test_resume_clears_the_idle_counter(self):
        mgr = _manager(self.home, idle_pause_after=2)
        with _judge("nothing written yet"):
            mgr.evaluate_after_turn("thinking", tool_calls=0)
            paused = mgr.evaluate_after_turn("thinking", tool_calls=0)
        assert paused["status"] == "paused"

        mgr.resume()

        assert mgr.state.idle_turns == 0
        with _judge("nothing written yet"):
            assert mgr.evaluate_after_turn("thinking", tool_calls=0)["should_continue"] is True


# ── stall: the same judge reason in a row ─────────────────────────────


class TestStallPause(_HomeCase):
    def test_three_similar_reasons_pause_at_the_third(self):
        mgr = _manager(self.home, stall_pause_after=3)
        reason = "the report file report.md does not exist yet"
        with _judge(reason):
            first = mgr.evaluate_after_turn("one", tool_calls=1)
            second = mgr.evaluate_after_turn("two", tool_calls=1)
            third = mgr.evaluate_after_turn("three", tool_calls=1)

        assert (first["should_continue"], second["should_continue"]) == (True, True)
        assert third["should_continue"] is False
        assert third["status"] == "paused"
        assert mgr.state.paused_reason == "stall: same judge reason 3 times"

    def test_a_reword_of_the_same_reason_still_counts(self):
        mgr = _manager(self.home, stall_pause_after=2)
        with _judge("the file report.md does not exist"):
            mgr.evaluate_after_turn("one", tool_calls=1)
        with _judge("the file report.md does not exist yet"):
            second = mgr.evaluate_after_turn("two", tool_calls=1)

        assert second["should_continue"] is False
        assert mgr.state.similar_rejects == 2

    def test_a_different_reason_resets_the_counter(self):
        mgr = _manager(self.home, stall_pause_after=3)
        with _judge("the report file does not exist"):
            mgr.evaluate_after_turn("one", tool_calls=1)
            mgr.evaluate_after_turn("two", tool_calls=1)
        assert mgr.state.similar_rejects == 2

        with _judge("the summary section needs numbers from the database"):
            moved = mgr.evaluate_after_turn("three", tool_calls=1)

        assert moved["should_continue"] is True
        assert mgr.state.similar_rejects == 1
        assert mgr.state.status == "active"

    def test_resume_clears_the_stall_counter(self):
        mgr = _manager(self.home, stall_pause_after=2)
        reason = "the report file does not exist"
        with _judge(reason):
            mgr.evaluate_after_turn("one", tool_calls=1)
            assert mgr.evaluate_after_turn("two", tool_calls=1)["status"] == "paused"

        mgr.resume()

        assert (mgr.state.similar_rejects, mgr.state.last_reject) == (0, "")
        with _judge(reason):
            assert mgr.evaluate_after_turn("three", tool_calls=1)["should_continue"] is True


# ── the default: both keys 0 ──────────────────────────────────────────


class TestDefaultOff(_HomeCase):
    def test_ten_idle_turns_and_ten_same_reasons_never_pause(self):
        mgr = _manager(self.home)  # no limits section at all
        with _judge("the report file does not exist"):
            for _ in range(10):
                decision = mgr.evaluate_after_turn("thinking", tool_calls=0)

        assert decision["should_continue"] is True
        assert decision["status"] == "active"
        assert mgr.state.status == "active"
        # The counters still move; only the pause is opt-in.
        assert mgr.state.idle_turns == 10
        assert mgr.state.similar_rejects == 10

    def test_an_explicit_zero_is_off(self):
        mgr = _manager(self.home, idle_pause_after=0, stall_pause_after=0)
        with _judge("the report file does not exist"):
            for _ in range(5):
                decision = mgr.evaluate_after_turn("thinking", tool_calls=0)

        assert decision["should_continue"] is True
        assert mgr.state.status == "active"

    def test_garbage_in_the_keys_is_off(self):
        mgr = _manager(self.home, idle_pause_after="soon", stall_pause_after=-3)
        with _judge("the report file does not exist"):
            for _ in range(5):
                decision = mgr.evaluate_after_turn("thinking", tool_calls=0)

        assert decision["should_continue"] is True
        assert mgr.state.status == "active"


# ── done and blocked are never limited ────────────────────────────────


class TestTerminalVerdicts(_HomeCase):
    def test_a_done_verdict_wins_over_a_tripped_idle_limit(self):
        mgr = _manager(self.home, idle_pause_after=1)
        with patch.object(goals.GoalManager, "_judge_target",
                          return_value=("done", "report.md is complete", False, None, False)):
            decision = mgr.evaluate_after_turn("Here it is.", tool_calls=0)

        assert decision["verdict"] == "done"
        assert mgr.state.status == "done"

    def test_a_blocked_verdict_keeps_its_own_pause_reason(self):
        mgr = _manager(self.home, idle_pause_after=1)
        with patch.object(goals.GoalManager, "_judge_target",
                          return_value=("blocked", "the source data is not available", False, None, False)):
            decision = mgr.evaluate_after_turn("I cannot do it.", tool_calls=0)

        assert decision["verdict"] == "blocked"
        assert mgr.state.paused_reason.startswith("judged unachievable:")


# ── goals.multi: the item path uses the item reason ───────────────────


class TestItems(_HomeCase):
    def _multi_manager(self, home, **limits) -> goals.GoalManager:
        (home / "config.yaml").write_text(
            json.dumps({"goals": {"multi": True, "limits": limits}}), encoding="utf-8")
        mgr = goals.GoalManager(session_id=SID, default_max_turns=100)
        mgr.set(GOAL)
        mgr.add_item("a", "write the intro", check="intro section exists")
        return mgr

    def test_idle_continuations_pause_the_item_loop(self):
        mgr = self._multi_manager(self.home, idle_pause_after=2)
        with _judge("the intro section is missing"):
            first = mgr.evaluate_after_turn("thinking", tool_calls=0)
            second = mgr.evaluate_after_turn("thinking", tool_calls=0)

        assert first["should_continue"] is True
        assert second["should_continue"] is False
        assert mgr.state.paused_reason == "goal items need the owner: a"
        assert mgr.item("a").decision["source"] == "idle: 2 continuations without a tool call"

    def test_the_same_item_reason_pauses_the_item_loop(self):
        mgr = self._multi_manager(self.home, stall_pause_after=2)
        with _judge("the intro section is missing"):
            mgr.evaluate_after_turn("one", tool_calls=1)
            second = mgr.evaluate_after_turn("two", tool_calls=1)

        assert second["should_continue"] is False
        assert mgr.state.paused_reason == "goal items need the owner: a"
        assert mgr.item("a").decision["source"] == "stall: same judge reason 2 times"

    def test_the_item_path_is_unchanged_without_the_keys(self):
        mgr = self._multi_manager(self.home)
        with _judge("the intro section is missing"):
            for _ in range(10):
                decision = mgr.evaluate_after_turn("thinking", tool_calls=0)

        assert decision["should_continue"] is True
        assert mgr.state.status == "active"


# ── old state_meta rows load ──────────────────────────────────────────


class TestStateRows(_HomeCase):
    def test_a_row_without_the_new_fields_loads(self):
        _config(self.home)
        raw = json.dumps({"goal": GOAL, "status": "active", "turns_used": 3})

        state = goals.GoalState.from_json(raw)

        assert (state.idle_turns, state.similar_rejects, state.last_reject) == (0, 0, "")
        assert state.goal == GOAL

    def test_the_new_fields_round_trip(self):
        _config(self.home)
        state = goals.GoalState(goal=GOAL, idle_turns=2, similar_rejects=4, last_reject="no file yet")

        loaded = goals.GoalState.from_json(state.to_json())

        assert (loaded.idle_turns, loaded.similar_rejects) == (2, 4)
        assert loaded.last_reject == "no file yet"


# ── the tool-call count helper ────────────────────────────────────────


class TestCountTurnToolCalls(unittest.TestCase):
    def test_it_counts_the_assistant_tool_calls_of_the_turn(self):
        result = {
            "messages": [
                {"role": "user", "content": "old"},
                {"role": "assistant", "content": "old answer"},
                {"role": "user", "content": "do it"},
                {"role": "assistant", "tool_calls": [{"id": "1"}, {"id": "2"}]},
                {"role": "tool", "content": "ok"},
                {"role": "assistant", "content": "done"},
            ],
            "current_turn_user_idx": 2,
        }

        assert goals.count_turn_tool_calls(result) == 2

    def test_a_turn_without_a_tool_call_is_zero(self):
        result = {
            "messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}],
            "current_turn_user_idx": 0,
        }

        assert goals.count_turn_tool_calls(result) == 0

    def test_an_unproven_anchor_scans_the_whole_list(self):
        result = {"messages": [{"role": "assistant", "tool_calls": [{"id": "1"}]}]}

        assert goals.count_turn_tool_calls(result) == 1

    def _check_an_unusable_result_is_unknown(self, result):
        assert goals.count_turn_tool_calls(result) is None

    def test_an_unusable_result_is_unknown_0(self):
        self._check_an_unusable_result_is_unknown(None)

    def test_an_unusable_result_is_unknown_1(self):
        self._check_an_unusable_result_is_unknown("text")

    def test_an_unusable_result_is_unknown_2(self):
        self._check_an_unusable_result_is_unknown({})

    def test_an_unusable_result_is_unknown_3(self):
        self._check_an_unusable_result_is_unknown({"messages": "not a list"})
