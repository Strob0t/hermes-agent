# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""gl1: waiting goal items with wake triggers; the loop pauses for the owner only when no item can move.

The tests show:
 - a ``waiting`` item is neither open nor an owner item, so it causes no owner pause;
 - each trigger (at, file with regex, job, item) sets the item back to ``open``;
 - an item that becomes ``done`` opens the items that wait on it;
 - with only waiting items left the loop parks (no pause), and a fired trigger lifts the park;
 - the owner pause comes only when no item is open or waiting;
 - a stalled item becomes an ``owner`` item with the judge reason and the loop continues;
 - the item continuation prompt names goal_wait and has no "say so clearly and stop";
 - a stored state without the new fields loads unchanged.
Each test uses its own temp HERMES_HOME; nothing is written to ~/.hermes.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

DONE = ("done", "the check passed", False, None, False)
CONTINUE = ("continue", "the check still fails", False, None, False)
JUDGE = "hermes_cli.goals.manager.judge_goal"


class AutonomyCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)

    def config(self, **goal_keys) -> None:
        cfg = {"multi": True, "agent_tools": True, **goal_keys}
        (self.home / "config.yaml").write_text(json.dumps({"goals": cfg}), encoding="utf-8")

    def manager(self, sid: str, **goal_keys) -> goals.GoalManager:
        self.config(**goal_keys)
        mgr = goals.GoalManager(session_id=sid, default_max_turns=20)
        mgr.set("ship the release")
        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
        mgr.add_item("b", "tag the release", "git tag | grep v1")
        return mgr


class TestWaitingItems(AutonomyCase):
    def test_waiting_item_is_not_open_and_not_owner(self):
        mgr = self.manager("s-gl1-1")
        mgr.set_item_waiting("a", "wait for CI", {"at": time.time() + 3600})
        self.assertEqual(mgr.item("a").status, "waiting")
        self.assertNotIn("a", [i.id for i in mgr.state.open_items()])
        self.assertNotIn("a", [i.id for i in mgr.state.owner_items()])

    def test_waiting_item_causes_no_owner_pause(self):
        mgr = self.manager("s-gl1-2")
        mgr.set_item_waiting("a", "wait for CI", {"at": time.time() + 3600})
        with patch(JUDGE, side_effect=[DONE]):
            decision = mgr.evaluate_after_turn("b tagged")
        self.assertEqual(mgr.item("b").status, "done")
        self.assertEqual(mgr.state.status, "active")
        self.assertEqual(decision["verdict"], "wait")
        self.assertFalse(decision["should_continue"])
        self.assertTrue(mgr.state.waiting_until > time.time())
        self.assertTrue(mgr.is_waiting())

    def test_park_waits_until_earliest_at(self):
        mgr = self.manager("s-gl1-3")
        at = time.time() + 120
        mgr.set_item_waiting("a", "wait", {"at": at})
        mgr.set_item_waiting("b", "wait", {"at": at + 500})
        with patch(JUDGE, side_effect=[]):
            mgr.evaluate_after_turn("nothing open")
        self.assertAlmostEqual(mgr.state.waiting_until, at, delta=1)

    def test_park_without_at_uses_poll_seconds(self):
        mgr = self.manager("s-gl1-4", wait={"poll_seconds": 42})
        mgr.set_item_waiting("a", "wait", {"file": str(self.tmp / "never")})
        mgr.set_item_waiting("b", "wait", {"item": "a"})
        before = time.time()
        with patch(JUDGE, side_effect=[]):
            decision = mgr.evaluate_after_turn("nothing open")
        self.assertEqual(decision["verdict"], "wait")
        self.assertAlmostEqual(mgr.state.waiting_until, before + 42, delta=2)
        # Deadline passed, trigger still not fired: the barrier holds and moves on by one interval.
        mgr.state.waiting_until = time.time() - 1
        self.assertTrue(mgr.is_waiting())
        self.assertEqual(mgr.item("a").status, "waiting")
        self.assertTrue(mgr.state.waiting_until > time.time())

    def test_fired_trigger_lifts_the_park_and_continues(self):
        mgr = self.manager("s-gl1-5")
        flag = self.tmp / "flag"
        mgr.set_item_waiting("a", "wait for flag", {"file": str(flag)})
        mgr.set_item_waiting("b", "wait for a", {"item": "a"})
        with patch(JUDGE, side_effect=[]):
            mgr.evaluate_after_turn("parked")
        self.assertTrue(mgr.is_waiting())
        flag.write_text("x")
        with patch(JUDGE, side_effect=[CONTINUE]):
            decision = mgr.evaluate_after_turn("checking")
        self.assertEqual(mgr.item("a").status, "open")
        self.assertTrue(decision["should_continue"])
        self.assertIn("a", decision["continuation_prompt"])


class TestTriggers(AutonomyCase):
    def wake(self, mgr):
        mgr._wake_waiting_items(mgr.state)

    def test_at_trigger_opens(self):
        mgr = self.manager("s-gl1-t1")
        mgr.set_item_waiting("a", "cooldown", {"at": time.time() + 3600})
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "waiting")
        mgr.item("a").wait["at"] = time.time() - 1
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "open")
        self.assertEqual(mgr.item("a").wait, {})

    def test_file_trigger_opens(self):
        mgr = self.manager("s-gl1-t2")
        path = self.tmp / "artifact.txt"
        mgr.set_item_waiting("a", "artifact", {"file": str(path)})
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "waiting")
        path.write_text("ready")
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "open")

    def test_file_trigger_with_regex_opens_only_on_match(self):
        mgr = self.manager("s-gl1-t3")
        path = self.tmp / "status.txt"
        path.write_text("state: running\n")
        mgr.set_item_waiting("a", "build", {"file": str(path), "regex": r"^state: (ok|failed)$"})
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "waiting")
        path.write_text("state: running\nstate: ok\n")
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "open")

    def test_job_trigger_opens(self):
        log = self.tmp / "jobs.log"
        mgr = self.manager("s-gl1-t4", wait={"job_log": str(log)})
        mgr.set_item_waiting("a", "job", {"job": "job-7"})
        log.write_text("2026-12-15\tEND\ttask=job-70\n2026-12-15\tSTART\ttask=job-7\n")
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "waiting")
        with log.open("a") as fh:
            fh.write("2026-12-15\tEND\ttask=job-7\n")
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "open")

    def test_job_trigger_is_off_without_job_log(self):
        mgr = self.manager("s-gl1-t5")
        log = self.tmp / "jobs.log"
        log.write_text("x\tEND\ttask=job-7\n")
        mgr.set_item_waiting("a", "job", {"job": "job-7"})
        self.wake(mgr)
        self.assertEqual(mgr.item("a").status, "waiting")

    def test_item_trigger_opens(self):
        mgr = self.manager("s-gl1-t6")
        mgr.set_item_waiting("b", "needs a", {"item": "a"})
        self.wake(mgr)
        self.assertEqual(mgr.item("b").status, "waiting")
        mgr.item("a").status = "done"
        self.wake(mgr)
        self.assertEqual(mgr.item("b").status, "open")

    def test_bad_trigger_is_refused(self):
        mgr = self.manager("s-gl1-t7")
        for bad in ({}, {"at": 1, "file": "/x"}, {"item": "a"}, {"item": "nope"}, "soon",
                    {"file": "/x", "regex": "("}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mgr.set_item_waiting("a", "wait", bad)
        with self.assertRaises(ValueError):
            mgr.set_item_waiting("a", "", {"at": 1})
        self.assertEqual(mgr.item("a").status, "open")


class TestDoneOpensWaiters(AutonomyCase):
    def test_judge_done_opens_item_waiters_in_the_same_evaluation(self):
        mgr = self.manager("s-gl1-d1")
        mgr.set_item_waiting("b", "needs a", {"item": "a"})
        with patch(JUDGE, side_effect=[DONE]):
            decision = mgr.evaluate_after_turn("a written")
        self.assertEqual(mgr.item("a").status, "done")
        self.assertEqual(mgr.item("b").status, "open")
        self.assertTrue(decision["should_continue"])
        self.assertEqual(mgr.state.status, "active")

    def test_set_item_status_done_opens_waiters(self):
        mgr = self.manager("s-gl1-d2")
        mgr.set_item_waiting("b", "needs a", {"item": "a"})
        mgr.set_item_status("a", "done")
        self.assertEqual(goals.GoalManager(session_id="s-gl1-d2").item("b").status, "open")


class TestOwnerPause(AutonomyCase):
    def test_owner_pause_only_when_nothing_moves(self):
        mgr = self.manager("s-gl1-o1")
        mgr.set_item_decision("a", "ship or hold?")
        mgr.set_item_waiting("b", "wait", {"at": time.time() + 3600})
        with patch(JUDGE, side_effect=[]):
            decision = mgr.evaluate_after_turn("waiting")
        self.assertEqual(mgr.state.status, "active")
        self.assertEqual(decision["verdict"], "wait")

        mgr.state.clear_wait()
        mgr.set_item_status("b", "blocked", "hard wall")
        with patch(JUDGE, side_effect=[]):
            decision = mgr.evaluate_after_turn("nothing can move")
        self.assertEqual(mgr.state.status, "paused")
        self.assertEqual(decision["verdict"], "blocked")
        self.assertIn("need the owner", mgr.state.paused_reason)

    def test_all_done_still_completes(self):
        mgr = self.manager("s-gl1-o2")
        with patch(JUDGE, side_effect=[DONE, DONE]):
            decision = mgr.evaluate_after_turn("both done")
        self.assertEqual(decision["status"], "done")


class TestStall(AutonomyCase):
    def test_stall_makes_owner_item_and_continues(self):
        mgr = self.manager("s-gl1-s1", limits={"stall_pause_after": 2})
        a_stuck = ("continue", "a: the API key is missing", False, None, False)
        b_progress = [("continue", f"b step {n}", False, None, False) for n in range(4)]
        with patch(JUDGE, side_effect=[a_stuck, b_progress[0]]):
            first = mgr.evaluate_after_turn("turn 1")
        self.assertTrue(first["should_continue"])
        mgr.item("b").status = "done"
        mgr._save()
        mgr.add_item("c", "write docs", "test -s DOCS.md")
        with patch(JUDGE, side_effect=[a_stuck, b_progress[1]]):
            mgr.evaluate_after_turn("turn 2")
        with patch(JUDGE, side_effect=[a_stuck, b_progress[2]]):
            decision = mgr.evaluate_after_turn("turn 3")
        self.assertEqual(mgr.state.status, "active")
        self.assertTrue(decision["should_continue"])
        stalled = [i for i in mgr.state.checked_subgoals() if i.status == "owner"]
        self.assertEqual(len(stalled), 1)
        self.assertTrue(stalled[0].decision["question"])
        self.assertIn("stall", stalled[0].decision["source"])

    def test_stall_on_last_open_item_pauses_for_owner(self):
        mgr = self.manager("s-gl1-s2", limits={"stall_pause_after": 2})
        mgr.set_item_status("b", "done")
        stuck = ("continue", "a: the API key is missing", False, None, False)
        with patch(JUDGE, side_effect=[stuck]):
            first = mgr.evaluate_after_turn("turn 1")
        self.assertTrue(first["should_continue"])
        with patch(JUDGE, side_effect=[stuck]):
            decision = mgr.evaluate_after_turn("turn 2")
        item = mgr.item("a")
        self.assertEqual(item.status, "owner")
        self.assertEqual(item.decision["question"], "a: the API key is missing")
        self.assertEqual(mgr.state.status, "paused")
        self.assertIn("need the owner", mgr.state.paused_reason)
        self.assertEqual(decision["verdict"], "blocked")

    def test_idle_makes_owner_item_and_continues(self):
        mgr = self.manager("s-gl1-s3", limits={"idle_pause_after": 1})
        with patch(JUDGE, side_effect=[CONTINUE, CONTINUE]):
            decision = mgr.evaluate_after_turn("talk only", tool_calls=0)
        self.assertEqual(mgr.state.status, "active")
        self.assertTrue(decision["should_continue"])
        self.assertEqual(len(mgr.state.owner_items()), 1)


class TestPrompt(AutonomyCase):
    def test_item_prompt_names_goal_wait_and_does_not_stop(self):
        mgr = self.manager("s-gl1-p1")
        prompt = mgr.next_continuation_prompt()
        self.assertNotIn("say so clearly and stop", prompt)
        self.assertIn("goal_decision", prompt)
        self.assertIn("goal_wait", prompt)
        self.assertIn("Stop only when no item can move.", prompt)

    def test_waiting_item_is_not_listed_as_work(self):
        mgr = self.manager("s-gl1-p2")
        mgr.set_item_waiting("b", "needs a", {"item": "a"})
        prompt = mgr.next_continuation_prompt()
        self.assertIn("- [open] a:", prompt)
        self.assertNotIn("- [waiting] b:", prompt)
        self.assertIn("[waiting] b", mgr.render_items())


class TestTool(AutonomyCase):
    def test_goal_wait_tool_sets_waiting(self):
        import tools.goal_tools
        from tools.registry import registry

        self.config()
        registry.dispatch("goal_set", {"goals": [
            {"id": "a", "text": "write the changelog", "check": "test -s CHANGELOG.md"},
            {"id": "b", "text": "tag the release", "check": "git tag | grep v1"}]}, session_id="s-gl1-w1")
        out = json.loads(registry.dispatch("goal_wait", {
            "goal_id": "b", "reason": "needs a", "trigger": {"item": "a"}}, session_id="s-gl1-w1"))
        self.assertNotIn("error", out)
        item = goals.GoalManager(session_id="s-gl1-w1").item("b")
        self.assertEqual(item.status, "waiting")
        self.assertEqual(item.wait, {"reason": "needs a", "item": "a"})
        bad = json.loads(registry.dispatch("goal_wait", {
            "goal_id": "b", "reason": "x", "trigger": {}}, session_id="s-gl1-w1"))
        self.assertIn("error", bad)


class TestOldState(AutonomyCase):
    def test_old_state_loads_unchanged(self):
        raw = json.dumps({
            "goal": "ship", "status": "active", "turns_used": 3, "max_turns": 20,
            "subgoals": [
                {"id": "a", "text": "write", "check": "test -s A", "status": "blocked", "last_reason": "wall"},
                {"id": "b", "text": "tag", "check": "git tag", "status": "owner",
                 "decision": {"question": "q?", "options": [], "recommendation": ""}},
                {"id": "c", "text": "docs", "check": "test -s D", "status": "open"},
                "plain criterion",
            ],
        })
        state = goals.GoalState.from_json(raw)
        self.assertEqual([i.status for i in state.checked_subgoals()], ["blocked", "owner", "open"])
        self.assertEqual([i.id for i in state.owner_items()], ["a", "b"])
        self.assertEqual(state.waiting_items(), [])
        self.assertTrue(all(i.wait == {} for i in state.subgoals))
        self.assertEqual(state.extra_criteria(), ["plain criterion"])
        again = goals.GoalState.from_json(state.to_json())
        self.assertEqual(again.subgoals, state.subgoals)
        self.assertNotIn('"wait"', json.dumps(state.subgoals[3].to_stored()))


if __name__ == "__main__":
    unittest.main()
