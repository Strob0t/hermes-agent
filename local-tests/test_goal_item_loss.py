# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Goal items must not get lost: ``/goal start`` keeps the list, and 2 writers keep each other's items."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals

SID = "s-item-loss"
JUDGE = "hermes_cli.goals.manager.judge_goal"
DONE = ("done", "the check passed", False, None, False)
ROUNDS = 40

# One writer process: real tool entry point, own store handle. argv: kind, prefix, rounds, start file.
WRITER = """
import sys, time
from pathlib import Path
import tools.goal_tools
from tools.registry import registry
kind, prefix, rounds, start = sys.argv[1], sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
registry.dispatch("goal_status", {}, session_id="s-item-loss")
Path(str(start) + "." + prefix).touch()
while not start.exists():
    time.sleep(0.001)
for i in range(rounds):
    if kind == "add":
        out = registry.dispatch("goal_set", {"goals": [
            {"id": f"{prefix}{i}", "text": f"work {prefix}{i}", "check": "true"}]}, session_id="s-item-loss")
    else:
        out = registry.dispatch("goal_progress", {"goal_id": prefix, "step": f"step {i}", "next": "go on"},
                                session_id="s-item-loss")
    if "recorded" not in str(out):
        print(f"{prefix}{i}: {out}")
"""


class LossCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"multi": True, "agent_tools": True}}), encoding="utf-8")
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)
        mgr = self.manager()
        mgr.set("ship the release")
        mgr.add_item("a", "write the changelog", "test -s CHANGELOG.md")
        mgr.add_item("b", "tag the release", "git tag | grep v1")

    def manager(self, sid=SID):
        return goals.GoalManager(session_id=sid, default_max_turns=20)

    def ids(self):
        return [i.id for i in self.manager().state.checked_subgoals()]


class TestStartCommand(LossCase):
    def command(self, arg):
        """The whole /goal command as the gateway runs it for a viewer."""
        from gateway.session_viewer_automation import invoke

        return invoke(None, "goal", SID, "command", [arg], {})["value"]

    def test_start_keeps_the_goal_and_its_open_items(self):
        self.manager().set_item_status("a", "done")
        for arg in ("start", "Start", "start 7"):
            for paused in (False, True):
                with self.subTest(arg=arg, paused=paused):
                    if paused:
                        self.manager().pause()
                    self.command(arg)
                    state = self.manager().state
                    self.assertEqual(state.goal, "ship the release")
                    self.assertEqual(state.status, "active")
                    self.assertEqual([(i.id, i.status) for i in state.checked_subgoals()],
                                     [("a", "done"), ("b", "open")])

    def test_start_without_a_goal_sets_no_goal_named_start(self):
        from hermes_cli import goal_command

        mgr = goals.GoalManager(session_id="s-item-loss-empty", default_max_turns=20)
        result = goal_command.dispatch_goal_command(mgr, "start", authorize_gate=lambda: None)

        self.assertFalse(result.kickoff)
        self.assertIsNone(goals.load_goal("s-item-loss-empty"))

    def test_an_intentional_new_goal_is_still_possible(self):
        for arg, goal in (("start the hotfix", "start the hotfix"), ("-- start", "start"),
                          ("ship the hotfix", "ship the hotfix")):
            with self.subTest(arg=arg):
                self.assertTrue(self.command(arg)["kickoff"])
                self.assertEqual(self.manager().state.goal, goal)


class TestTwoWriters(LossCase):
    def test_both_added_items_survive(self):
        first, second = self.manager(), self.manager()

        first.add_item("c", "from the first writer", "true")
        second.add_item("d", "from the second writer", "true")

        self.assertEqual(self.ids(), ["a", "b", "c", "d"])
        self.assertEqual([i.id for i in second.state.checked_subgoals()], ["a", "b", "c", "d"])

    def test_every_item_edit_keeps_the_other_writers_item(self):
        edits = {
            "remove_item": ("a",), "set_item_status": ("a", "done"), "set_item_progress": ("a", "step 1"),
            "update_item": ("a", "write the notes"), "set_item_decision": ("a", "json or yaml?"),
            "set_item_blocked": ("a", "no access"), "set_item_waiting": ("a", "wait for b", {"item": "b"}),
        }
        for name, args in edits.items():
            with self.subTest(edit=name):
                sid = f"{SID}-{name}"
                seed = self.manager(sid)
                seed.set("ship the release")
                seed.add_item("a", "write the changelog", "true")
                seed.add_item("b", "tag the release", "true")
                stale = self.manager(sid)
                self.manager(sid).add_item("new", "from the other writer", "true")

                getattr(stale, name)(*args)

                fresh = self.manager(sid)
                self.assertIsNotNone(fresh.item("new"))
                self.assertNotEqual(fresh.item("a"), goals.Subgoal(text="write the changelog", id="a", check="true"))

    def test_goal_add_keeps_the_other_writers_item(self):
        stale = self.manager()
        self.manager().add_item("c", "from the other writer", "true")
        stale.add_subgoal("keep the log short")

        self.assertEqual(self.ids(), ["a", "b", "c"])
        self.assertEqual(self.manager().state.extra_criteria(), ["keep the log short"])

    def test_remove_by_position_on_a_changed_list_is_refused(self):
        """Position 1 is another entry by now: removing it would lose an item nobody named."""
        for name, args in (("remove_subgoal", (1,)), ("clear_subgoals", ())):
            with self.subTest(edit=name):
                stale = self.manager()
                self.manager().remove_item(self.ids()[0])
                self.manager().add_item(f"new-{name}", "from the other writer", "true")
                expected = self.ids()

                with self.assertRaisesRegex(RuntimeError, "Goal changed while saving"):
                    getattr(stale, name)(*args)

                self.assertEqual(self.ids(), expected)
        self.manager().remove_subgoal(1)
        self.assertEqual(self.ids(), expected[1:])

    def test_a_criterion_for_a_replaced_goal_is_refused(self):
        """Desktop names the goal its dialog was opened against."""
        for guard in ("expected_title", "expected_created_at"):
            with self.subTest(guard=guard):
                self.manager().set("ship it")
                stale = self.manager()
                value = "ship it" if guard == "expected_title" else stale.state.created_at
                self.manager().set("ship it")
                with self.assertRaisesRegex(RuntimeError, "Goal changed while saving"):
                    stale.add_subgoal("for the first round", **{guard: value})
                self.assertEqual(self.manager().state.subgoals, [])

    def test_the_same_id_from_two_writers_is_refused_not_overwritten(self):
        first, second = self.manager(), self.manager()
        first.add_item("c", "from the first writer", "true")

        with self.assertRaises(ValueError):
            second.add_item("c", "from the second writer", "true")

        self.assertEqual(self.manager().item("c").text, "from the first writer")

    def test_an_edit_for_a_replaced_goal_does_not_land_in_the_new_goal(self):
        stale = self.manager()
        self.manager().set("ship the hotfix")

        with self.assertRaisesRegex(RuntimeError, "Goal changed while saving"):
            stale.add_item("c", "belongs to the old goal", "true")

        self.assertEqual(self.manager().state.goal, "ship the hotfix")
        self.assertEqual(self.ids(), [])

    def test_a_row_of_an_old_version_stays_readable_and_editable(self):
        old = {"goal": "old goal", "status": "active", "created_at": 1.5, "subgoals": ["plain criterion"],
               "items": [{"id": "x", "text": "old item", "check": "true"}]}
        goals._get_session_db().state_meta.set(f"goal:{SID}", json.dumps(old))
        first, second = self.manager(), self.manager()

        first.add_item("y", "new item", "true")
        second.add_item("z", "second new item", "true")

        self.assertEqual(self.ids(), ["x", "y", "z"])
        self.assertEqual(self.manager().state.extra_criteria(), ["plain criterion"])


class TestClaimWhileJudging(LossCase):
    def claim(self, during):
        def judge(*args, **kwargs):
            during()
            return DONE

        with patch(JUDGE, side_effect=judge) as judged:
            try:
                return self.manager().judge_item_claim("a", "I wrote it"), judged
            except ValueError as exc:
                return exc, judged

    def test_an_item_added_while_the_judge_runs_survives(self):
        result, judged = self.claim(lambda: self.manager().add_item("c", "added meanwhile", "true"))

        self.assertTrue(result["done"])
        self.assertEqual(judged.call_count, 1)
        self.assertEqual(self.ids(), ["a", "b", "c"])
        self.assertEqual(self.manager().item("a").status, "done")

    def test_a_verdict_on_the_old_check_does_not_close_a_rescoped_item(self):
        result, _ = self.claim(lambda: self.manager().update_item("a", check="test -s NOTES.md"))

        self.assertIsInstance(result, ValueError)
        self.assertEqual(self.manager().item("a").status, "open")
        self.assertEqual(self.manager().item("a").check, "test -s NOTES.md")


class TestPostTurnJudge(LossCase):
    def test_gateway_judge_keeps_an_item_added_meanwhile(self):
        """The way the gateway, the TUI and the viewer call it (already safe before the repair)."""
        def judge(*args, **kwargs):
            if self.manager().item("c") is None:
                self.manager().add_item("c", "added while the judge runs", "true")
            return DONE

        mgr = self.manager()
        with patch(JUDGE, side_effect=judge), mgr.unless_replaced():
            mgr.evaluate_after_turn("I wrote and tagged it")
        self.assertEqual(self.ids(), ["a", "b", "c"])


class TestManyRounds(LossCase):
    def test_two_threads_add_items(self):
        errors, gate = [], threading.Barrier(2)

        def write(prefix):
            gate.wait()
            for i in range(ROUNDS):
                try:
                    self.manager().add_item(f"{prefix}{i}", "work", "true")
                except (RuntimeError, ValueError) as exc:
                    errors.append(f"{prefix}{i}: {exc!r}")

        threads = [threading.Thread(target=write, args=(p,)) for p in ("t", "u")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(set(self.ids()), {"a", "b"} | {f"{p}{i}" for p in "tu" for i in range(ROUNDS)})

    def test_two_threads_use_goal_add(self):
        from hermes_cli import goal_command

        errors, gate = [], threading.Barrier(2)

        def write(prefix):
            gate.wait()
            for i in range(ROUNDS):
                result = goal_command.dispatch_goal_command(
                    self.manager(), f"add {prefix}{i}", authorize_gate=lambda: None)
                if result.error:
                    errors.append(result.output)

        threads = [threading.Thread(target=write, args=(p,)) for p in ("t", "u")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(set(self.manager().state.extra_criteria()), {f"{p}{i}" for p in "tu" for i in range(ROUNDS)})

    def processes(self, *writers):
        start = self.home / "start"
        procs = [subprocess.Popen([sys.executable, "-c", WRITER, kind, prefix, str(ROUNDS), str(start)],
                                  cwd=Path(goals.__file__).parents[2], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for kind, prefix in writers]
        for (_, prefix), proc in zip(writers, procs, strict=True):
            while not Path(f"{start}.{prefix}").exists() and proc.poll() is None:
                threading.Event().wait(0.01)
        start.touch()
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            self.assertEqual((proc.returncode, out), (0, ""), err[-2000:])

    def test_two_processes_add_items(self):
        self.processes(("add", "p"), ("add", "q"))

        missing = {f"{p}{i}" for p in "pq" for i in range(ROUNDS)} - set(self.ids())
        self.assertEqual(missing, set(), f"{len(missing)} of {2 * ROUNDS} items lost")

    def test_one_process_adds_items_while_one_changes_an_item(self):
        self.processes(("add", "p"), ("progress", "a"))

        missing = {f"p{i}" for i in range(ROUNDS)} - set(self.ids())
        self.assertEqual(missing, set(), f"{len(missing)} of {ROUNDS} items lost")
        self.assertEqual(self.manager().item("a").last_progress["step"], f"step {ROUNDS - 1}")


if __name__ == "__main__":
    unittest.main()
