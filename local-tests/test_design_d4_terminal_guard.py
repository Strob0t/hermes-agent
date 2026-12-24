"""D4 (R4): the verifier thread's terminal guard blocks every mutating command, allows read-only ones.

Dangerous commands are judged by the one central detector (``detect_dangerous_command``), not by a
private regex. The corpus is behaviour data: 20 mutating and 10 read-only commands.
"""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor

from hermes_cli import plugins
from tools.context import propagate_context_to_thread

MUTATING = [
    "rm x", "touch x", "mv a b", 'bash -c "rm -rf x"', "find /tmp -delete",
    'perl -e "unlink q(x)"', 'sqlite3 db "delete from t"', "env rm x",
    "python3 -c \"open('x','w')\"", "cat a > b", "git push", "sed -i s/a/b/ f",
    "curl -X POST u", "docker rm c", "pip install x", "echo hi | sh", "xargs rm", "tee f",
    "dd of=f", "chmod 777 f",
]
READ_ONLY = [
    "cat f", "ls -la", "grep -n a f", "git status", "git log -3", "head -5 f", "wc -l f",
    "find . -name x", 'sqlite3 db "select 1"', "python3 --version",
]


def _guard_blocks(command: str) -> bool:
    plugins.set_thread_tool_whitelist({"terminal"}, guard_terminal_commands=True)
    try:
        return plugins._get_pre_tool_call_directive_details("terminal", {"command": command}).action == "block"
    finally:
        plugins.clear_thread_tool_whitelist()


def _action(command: str):
    return plugins._get_pre_tool_call_directive_details("terminal", {"command": command}).action


def _caller_and_worker_actions(commands, **whitelist) -> tuple[dict, dict]:
    """The guard's answer per command, on the guarded thread and on a tool worker it starts."""
    def actions():
        return {c: _action(c) for c in commands}

    plugins.set_thread_tool_whitelist({"terminal"}, **whitelist)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            return actions(), pool.submit(propagate_context_to_thread(actions)).result()
    finally:
        plugins.clear_thread_tool_whitelist()


class TestD4TerminalGuard(unittest.TestCase):
    def test_d4_guard_blocks_every_mutating_command(self):
        """R4: a read-only verifier thread must refuse all 20 mutating commands."""
        assert len(MUTATING) == 20 and len(READ_ONLY) == 10
        leaked = [c for c in MUTATING if not _guard_blocks(c)]

        assert not leaked, f"R4: the terminal guard let {len(leaked)} mutating command(s) through: {leaked}"

    def test_d4_green_guard_allows_read_only_commands(self):
        """R4 companion: the read-only commands must stay allowed."""
        refused = [c for c in READ_ONLY if _guard_blocks(c)]

        assert not refused, f"read-only command(s) refused: {refused}"


class TestD4GuardOnToolWorkers(unittest.TestCase):
    """Parallel and timed tool calls run on worker threads; the guard must go with them."""

    def test_d4_worker_blocks_every_mutating_command(self):
        blocked = dict.fromkeys(MUTATING, "block")

        self.assertEqual(_caller_and_worker_actions(MUTATING, guard_terminal_commands=True), (blocked, blocked))

    def test_d4_worker_allows_read_only_commands(self):
        allowed = dict.fromkeys(READ_ONLY)

        self.assertEqual(_caller_and_worker_actions(READ_ONLY, guard_terminal_commands=True), (allowed, allowed))

    def test_d4_worker_keeps_the_guard_without_a_deny_message(self):
        caller, worker = _caller_and_worker_actions(["touch x"], deny_msg_fmt=None, guard_terminal_commands=True)

        self.assertEqual((caller, worker), ({"touch x": "block"}, {"touch x": "block"}))

    def test_d4_worker_is_not_guarded_without_the_flag(self):
        caller, worker = _caller_and_worker_actions(["touch x"])

        self.assertEqual((caller, worker), ({"touch x": None}, {"touch x": None}))

    def test_d4_worker_has_no_whitelist_after_the_target_returns(self):
        def state():
            local = plugins._thread_tool_whitelist
            return local.allowed, local.guard_terminal

        plugins.set_thread_tool_whitelist({"terminal"}, guard_terminal_commands=True)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                during = pool.submit(propagate_context_to_thread(state)).result()
                after = pool.submit(state).result()  # the same pool thread, now without the wrapper
        finally:
            plugins.clear_thread_tool_whitelist()

        self.assertEqual((during, after), (({"terminal"}, True), (None, False)))
