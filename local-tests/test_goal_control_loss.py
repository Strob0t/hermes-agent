# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""A goal command, a first ``goal_set`` and the CLI's turn verdict keep an item another writer adds meanwhile.

The other writer runs at the worst moment: the command has loaded and edited its copy, its row is not
written yet (``LossCase`` and the item edits themselves: test_goal_item_loss.py).
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from hermes_cli.goals import manager as goals
from test_goal_item_loss import DONE, JUDGE, SID, LossCase

CONTINUE = ("continue", "not yet", False, None, False)
ROUNDS = 25

# One process of a pair. argv: kind, prefix, rounds, start file (holds the common start time).
WRITER = """
import sys, time
from pathlib import Path
import tools.goal_tools
from gateway.session_viewer_automation import invoke
from tools.registry import registry
kind, prefix, rounds, start = sys.argv[1], sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
registry.dispatch("goal_status", {}, session_id="s-item-loss")
Path(str(start) + "." + prefix).touch()
while not start.exists() or not start.read_text():
    time.sleep(0.001)
begin = float(start.read_text())
def put(item, sid):
    return registry.dispatch("goal_set", {"goals": [{"id": item, "text": f"work {item}", "check": "true"}]}, session_id=sid)
for i in range(rounds):
    if kind == "first":  # both processes open session i at the same moment
        time.sleep(max(0, begin + i * 0.2 - time.time()))
        out = put(prefix, f"first-{i}")
        ok = "recorded" in str(out)
    elif kind == "add":
        out = put(f"{prefix}{i}", "s-item-loss")
        ok = "recorded" in str(out)
    else:
        for arg in ("pause", "resume", "gate add true", "start"):
            out = invoke(None, "goal", "s-item-loss", "command", [arg], {})
            ok = "error" not in out and not out["value"]["error"]
            if not ok:
                break
    if not ok:
        print(f"{prefix}{i}: {out}")
"""


class ControlCase(LossCase):
    def command(self, arg, sid=SID):
        """The whole /goal command as the gateway runs it for a viewer."""
        from gateway.session_viewer_automation import invoke

        return invoke(None, "goal", sid, "command", [arg], {})["value"]

    def tool(self, name, args, sid=SID):
        import tools.goal_tools
        from tools.registry import registry

        return str(registry.dispatch(name, args, session_id=sid))

    def goal_set(self, item, sid=SID):
        return self.tool("goal_set", {"goals": [{"id": item, "text": f"work {item}", "check": "true"}]}, sid)

    def seed(self, sid):
        mgr = self.manager(sid)
        mgr.set("ship the release")
        mgr.add_item("a", "write the changelog", "true")

    def stored(self, sid=SID):
        state = goals.load_goal(sid)
        return state, [i.id for i in state.checked_subgoals()]

    @contextmanager
    def before_the_write(self, other):
        """Run ``other`` once: after the next manager edited its copy, before it writes the row."""
        real, waiting = goals.GoalManager._save, [other]

        def _save(mgr, **kwargs):
            if waiting:
                waiting.pop()()
            return real(mgr, **kwargs)

        with patch.object(goals.GoalManager, "_save", _save):
            yield
        self.assertEqual(waiting, [], "the other writer never ran")


class TestGoalCommands(ControlCase):
    def test_a_command_keeps_an_item_added_meanwhile(self):
        commands = {
            "pause": lambda s: s.status == "paused",
            "resume": lambda s: s.status == "active" and s.round == 1,
            "start": lambda s: s.status == "active" and s.round == 1,
            "continue 5": lambda s: s.max_turns == 5,
            "gate add true": lambda s: [g.command for g in s.gates] == ["true"],
            f"wait {os.getpid()}": lambda s: s.waiting_on_pid == os.getpid(),
        }
        for arg, landed in commands.items():
            with self.subTest(command=arg):
                sid = f"cmd-{arg.split()[0]}"
                self.seed(sid)
                with self.before_the_write(lambda: self.goal_set("new", sid)):
                    result = self.command(arg, sid)

                state, ids = self.stored(sid)
                self.assertFalse(result["error"], result["output"])
                self.assertEqual(ids, ["a", "new"])
                self.assertTrue(landed(state), state)

    def test_unwait_keeps_an_item_added_meanwhile(self):
        self.command(f"wait {os.getpid()}")
        with self.before_the_write(lambda: self.goal_set("new")):
            self.command("unwait")

        state, ids = self.stored()
        self.assertEqual(ids, ["a", "b", "new"])
        self.assertIsNone(state.waiting_on_pid)

    def test_contract_and_done_keep_an_item_added_meanwhile(self):
        contract = goals.GoalContract(verification="the tag exists")
        for name, args, landed in (("set_contract", (contract,), lambda s: s.contract == contract),
                                   ("mark_done", ("shipped",), lambda s: s.status == "done")):
            with self.subTest(call=name):
                self.seed(name)
                with self.before_the_write(lambda: self.goal_set("new", name)):
                    getattr(self.manager(name), name)(*args)

                state, ids = self.stored(name)
                self.assertEqual(ids, ["a", "new"])
                self.assertTrue(landed(state), state)

    def test_a_command_never_touches_a_goal_that_replaced_the_loaded_one(self):
        for arg in ("pause", "resume", "clear", "gate add true"):
            with self.subTest(command=arg):
                sid = f"replaced-{arg.split()[0]}"
                self.seed(sid)

                def replace():
                    self.manager(sid).set("ship the hotfix")
                    self.goal_set("fix", sid)

                with self.before_the_write(replace):
                    result = self.command(arg, sid)

                state, ids = self.stored(sid)
                self.assertTrue(result["error"])
                self.assertIn("Goal changed while saving", result["output"])
                self.assertIsNone(result["clear_pending"])
                self.assertEqual((state.goal, state.status, state.gates, ids), ("ship the hotfix", "active", [], ["fix"]))

    def test_a_command_the_store_did_not_take_reports_no_success(self):
        from persistence.core.errors import StoreContention

        meta = type(goals._get_session_db().state_meta)

        def busy(*args, **kwargs):
            raise StoreContention("database is locked")

        with patch.object(meta, "set", busy), patch.object(meta, "replace", busy):
            result = self.command("pause")

        self.assertTrue(result["error"], result["output"])
        self.assertEqual(self.stored()[0].status, "active")

    def test_a_new_goal_takes_over_an_item_confirmed_meanwhile(self):
        with self.before_the_write(lambda: self.manager().set_item_status("a", "done")):
            self.assertTrue(self.command("ship the hotfix")["kickoff"])

        state, ids = self.stored()
        self.assertEqual((state.goal, ids), ("ship the hotfix", ["a"]))

    def test_an_expired_item_park_keeps_an_item_added_meanwhile(self):
        """The recheck before a queued continuation runs moves the park of waiting items on."""
        mgr = self.manager()
        for item in ("a", "b"):
            mgr.set_item_waiting(item, "wait", {"file": str(self.home / "never")})
        mgr.evaluate_after_turn("nothing open")
        state = goals.load_goal(SID)
        state.waiting_until = time.time() - 1
        goals.save_goal(SID, state)

        with self.before_the_write(lambda: self.goal_set("new")):
            self.manager().is_waiting()

        self.assertEqual(self.stored()[1], ["a", "b", "new"])

    def test_an_owner_message_keeps_an_item_added_meanwhile(self):
        with self.before_the_write(lambda: self.goal_set("new")):
            self.assertEqual(self.manager().on_owner_message("wait, look at this first"), "paused")

        state, ids = self.stored()
        self.assertEqual((state.status, ids), ("paused", ["a", "b", "new"]))


class TestClear(ControlCase):
    """The rule: clear ends the goal with every item in it, an item added at the same moment too. The item
    stays in the cleared row and comes back with /goal resume. After the clear an add is refused, loudly."""

    def test_an_item_added_just_before_the_clear_lands_comes_back_with_resume(self):
        for arg in ("clear", "stop", "done"):
            with self.subTest(command=arg):
                self.seed(arg)
                with self.before_the_write(lambda: self.goal_set("new", arg)):
                    result = self.command(arg, arg)

                state, ids = self.stored(arg)
                self.assertEqual((result["clear_pending"], state.status, ids), ("clear", "cleared", ["a", "new"]))
                self.command("resume", arg)
                state, ids = self.stored(arg)
                self.assertEqual((state.status, ids), ("active", ["a", "new"]))

    def test_an_item_that_comes_after_the_clear_is_refused_not_dropped(self):
        with self.before_the_write(lambda: self.command("clear")):
            out = self.goal_set("late")

        self.assertIn("error", out)
        self.assertIn("no active goal", out)
        state, ids = self.stored()
        self.assertEqual((state.status, ids), ("cleared", ["a", "b"]))


class TestFirstGoalSet(ControlCase):
    def test_two_first_goal_sets_share_one_goal(self):
        """No row at all, a cleared goal, a finished goal, an unreadable row: goal_set opens a new goal."""
        def no_row(sid):
            pass

        def cleared(sid):
            self.seed(sid)
            self.command("clear", sid)

        def finished(sid):
            self.seed(sid)
            self.manager(sid).mark_done("shipped")

        def unreadable(sid):
            goals._get_session_db().state_meta.set(f"goal:{sid}", "{broken")

        for before in (no_row, cleared, finished, unreadable):
            with self.subTest(before=before.__name__):
                sid = f"first-{before.__name__}"
                before(sid)
                with self.before_the_write(lambda: self.assertIn("recorded", self.goal_set("one", sid))):
                    self.assertIn("recorded", self.goal_set("two", sid))

                state, ids = self.stored(sid)
                self.assertEqual((state.goal, state.status, ids), ("work one", "active", ["one", "two"]))

    def test_one_goal_set_still_opens_a_goal(self):
        self.assertIn("recorded", self.goal_set("one", "single"))

        state, ids = self.stored("single")
        self.assertEqual((state.goal, state.status, ids), ("work one", "active", ["one"]))


class _CLI:
    """The real post-turn hook of the classic CLI on a manager it keeps for many turns."""

    def __init__(self, mgr):
        self._mgr = mgr
        self.agent = None
        self.session_id = SID
        self.conversation_history = [{"role": "assistant", "content": "I did it"}]
        self._pending_input = queue.Queue()
        self._last_turn_interrupted = self._last_turn_failed = False
        self._last_turn_result = {"messages": []}

    def _get_goal_manager(self):
        return self._mgr

    def _last_assistant_response_text(self):
        return "I did it"

    def after_turn(self):
        from hermes_cli.cli_loops_mixin import CLILoopsMixin

        CLILoopsMixin._maybe_continue_goal_after_turn(self)


class TestLocalCLI(ControlCase):
    def judged_turn(self, mgr, verdict, meanwhile=None):
        waiting = [meanwhile] if meanwhile else []

        def judge(*args, **kwargs):
            if waiting:
                waiting.pop()()
            return verdict

        cli = _CLI(mgr)
        with patch(JUDGE, side_effect=judge) as judged:
            cli.after_turn()
        return cli, judged

    def test_an_item_added_while_the_judge_runs_survives(self):
        cli, _ = self.judged_turn(self.manager(), CONTINUE, lambda: self.goal_set("new"))

        state, ids = self.stored()
        self.assertEqual(ids, ["a", "b", "new"])
        self.assertEqual(state.turns_used, 1)
        self.assertIn("new", cli._pending_input.get_nowait())

    def test_a_done_verdict_does_not_finish_a_goal_with_a_new_item(self):
        verdicts = {"new": CONTINUE}

        def judge(text, *args, **kwargs):
            if self.manager().item("new") is None:
                self.goal_set("new")
            return verdicts["new"] if text.startswith("work new") else DONE

        with patch(JUDGE, side_effect=judge):
            _CLI(self.manager()).after_turn()

        state, _ = self.stored()
        self.assertEqual(state.status, "active")
        self.assertEqual([(i.id, i.status) for i in state.checked_subgoals()],
                         [("a", "done"), ("b", "done"), ("new", "open")])

    def test_an_item_the_turn_itself_added_survives(self):
        """No race at all: the CLI's manager was loaded before the turn, the tool wrote during it."""
        held = self.manager()
        self.goal_set("new")
        _, judged = self.judged_turn(held, CONTINUE)

        self.assertEqual(self.stored()[1], ["a", "b", "new"])
        self.assertEqual(judged.call_count, 3)

    def test_a_goal_set_while_the_judge_runs_is_not_overwritten(self):
        cli, _ = self.judged_turn(self.manager(), CONTINUE, lambda: self.manager().set("ship the hotfix"))

        self.assertEqual(self.stored()[0].goal, "ship the hotfix")
        self.assertTrue(cli._pending_input.empty())

    def test_a_writer_that_never_stops_costs_few_judge_rounds(self):
        count = [0]

        def judge(*args, **kwargs):
            count[0] += 1
            self.goal_set(f"n{count[0]}")
            return CONTINUE

        with patch(JUDGE, side_effect=judge):
            _CLI(self.manager()).after_turn()

        self.assertLess(count[0], 20)
        self.assertEqual(self.stored()[1], ["a", "b", *(f"n{i + 1}" for i in range(count[0]))])


class TestResumeWithoutAnotherWriter(ControlCase):
    def test_a_usual_resume_keeps_the_open_items(self):
        budget = "turn budget exhausted (20/20)"
        states = {
            "active": lambda m: None, "paused": lambda m: m.pause(), "budget": lambda m: m.pause(budget),
            "cleared": lambda m: m.clear(), "done": lambda m: m.mark_done("shipped"),
        }
        for name, prepare in states.items():
            for arg in ("resume", "Resume", "continue", "resume 7", "resume last goal"):
                with self.subTest(before=name, command=arg):
                    sid = f"usual-{name}-{arg}"
                    self.seed(sid)
                    for item in ("i1", "i2", "s1"):
                        self.goal_set(item, sid)
                    self.manager(sid).set_item_status("a", "done")
                    prepare(self.manager(sid))
                    self.command(arg, sid)

                    state, _ = self.stored(sid)
                    self.assertEqual((state.goal, state.status), ("ship the release", "active"))
                    self.assertEqual([(i.id, i.status) for i in state.checked_subgoals()],
                                     [("a", "done"), ("i1", "open"), ("i2", "open"), ("s1", "open")])

    def test_resume_on_a_manager_held_since_before_the_items(self):
        """The classic CLI without a gateway keeps one manager for the whole session."""
        from hermes_cli.gateway_automation import dispatch_goal_command

        held = self.manager()
        for item in ("i1", "i2"):
            self.goal_set(item)
        dispatch_goal_command(held, "resume", authorize_gate=lambda: None)

        self.assertEqual(self.stored()[1], ["a", "b", "i1", "i2"])


class TestOtherWrites(ControlCase):
    def test_a_compression_without_a_gateway_takes_a_new_item_along(self):
        """migrate_goal_to_session copies the row to the next session and archives the old one."""
        real, waiting = goals.save_goal, [lambda: self.goal_set("new")]

        def save_goal(*args, **kwargs):
            if waiting:
                waiting.pop()()
            return real(*args, **kwargs)

        with patch.object(goals, "save_goal", save_goal):
            self.assertTrue(goals.migrate_goal_to_session(SID, "next-session"))

        self.assertEqual(waiting, [])
        self.assertEqual(self.stored("next-session")[1], ["a", "b", "new"])
        self.assertEqual(self.stored("next-session")[0].status, "active")
        self.assertEqual(self.stored()[0].status, "cleared")

    def test_the_idle_blocker_check_keeps_an_item_added_meanwhile(self):
        def due(sid):
            self.seed(sid)
            state = goals.load_goal(sid)
            state.status, state.paused_reason = "paused", goals.NEEDS_USER_PAUSE_PREFIX + "no access"
            state.last_verdict, state.next_blocker_check_at = "needs_external", 1.0
            goals.save_goal(sid, state)
            return self.manager(sid)

        mgr = due("blocker-start")
        with self.before_the_write(lambda: self.goal_set("new", "blocker-start")):
            self.assertEqual(mgr.start_blocker_verify()["verdict"], "verify")
        self.assertEqual(self.stored("blocker-start")[1], ["a", "new"])

        mgr = due("blocker-abandon")
        mgr.start_blocker_verify()
        with self.before_the_write(lambda: self.goal_set("new", "blocker-abandon")):
            mgr.abandon_blocker_verify(verify_at=mgr.state.next_blocker_check_at)
        state, ids = self.stored("blocker-abandon")
        self.assertEqual((state.blocker_checks, ids), (1, ["a", "new"]))


class TestRestartLimit(ControlCase):
    def test_a_goal_replaced_at_the_restart_limit_does_not_stop_the_scan(self):
        """2 sessions at the limit: the first is replaced meanwhile, the second is still paused."""
        import asyncio

        from hermes_cli import goal_restart

        (self.home / "config.yaml").write_text(
            json.dumps({"goals": {"multi": True, "resume_on_start": True}}), encoding="utf-8")
        db = goals._get_session_db()
        for sid in ("limit-1", "limit-2"):
            self.seed(sid)
            goal_restart._write(db, sid, {"session_id": sid, "platform": "", "boot_id": "old", "resumes": 99})

        async def nothing(*args):
            return None

        with (patch.object(goal_restart, "_settle_cut_turn", nothing),
              patch.object(goal_restart, "session_owned", lambda *a: False),
              self.before_the_write(lambda: self.manager("limit-1").set("ship the hotfix"))):
            asyncio.run(goal_restart.resume_interrupted_goals("new", None))

        self.assertEqual([(self.stored(s)[0].goal, self.stored(s)[0].status) for s in ("limit-1", "limit-2")],
                         [("ship the hotfix", "active"), ("ship the release", "paused")])


class TestManyRounds(ControlCase):
    def processes(self, *writers):
        start = self.home / "start"
        procs = [subprocess.Popen([sys.executable, "-c", WRITER, kind, prefix, str(ROUNDS), str(start)],
                                  cwd=Path(goals.__file__).parents[2], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for kind, prefix in writers]
        for (_, prefix), proc in zip(writers, procs, strict=True):
            while not Path(f"{start}.{prefix}").exists() and proc.poll() is None:
                threading.Event().wait(0.01)
        start.write_text(str(time.time() + 0.2), encoding="utf-8")
        for proc in procs:
            out, err = proc.communicate(timeout=170)
            self.assertEqual((proc.returncode, out), (0, ""), err[-2000:])

    def test_one_process_adds_items_while_one_runs_goal_commands(self):
        self.processes(("add", "p"), ("commands", "x"))

        missing = {f"p{i}" for i in range(ROUNDS)} - set(self.stored()[1])
        self.assertEqual(missing, set(), f"{len(missing)} of {ROUNDS} items lost")
        self.assertEqual(len(self.stored()[0].gates), ROUNDS)

    def test_two_processes_open_the_same_sessions(self):
        self.processes(("first", "p"), ("first", "q"))

        lost = [i for i in range(ROUNDS) if set(self.stored(f"first-{i}")[1]) != {"p", "q"}]
        self.assertEqual(lost, [], f"an item lost in {len(lost)} of {ROUNDS} sessions")


if __name__ == "__main__":
    unittest.main()
