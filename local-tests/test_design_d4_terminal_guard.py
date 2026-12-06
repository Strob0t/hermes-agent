"""D4 (R4): the verifier thread's terminal guard blocks every mutating command, allows read-only ones.

Dangerous commands are judged by the one central detector (``detect_dangerous_command``), not by a
private regex. The corpus is behaviour data: 20 mutating and 10 read-only commands.
"""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

from hermes_cli import plugins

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


def _detector_blocks(command: str) -> bool:
    from tools.approval_detection import detect_dangerous_command

    return bool(detect_dangerous_command(command)[0])


def _table() -> str:
    rows = ["command | regex blocks | detect_dangerous_command blocks | guard blocks"]
    for kind, commands in (("mutating", MUTATING), ("read-only", READ_ONLY)):
        for command in commands:
            rows.append(" | ".join((
                f"{command}  [{kind}]",
                str(bool(plugins.MUTATING_COMMAND_RE.search(command))),
                str(_detector_blocks(command)),
                str(_guard_blocks(command)),
            )))
    return "\n".join(rows)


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

    def test_d4_corpus_table(self):
        """Prints the corpus table; writes it to $D4_CORPUS_OUT when that is set."""
        table = _table()
        print(table)
        out = os.environ.get("D4_CORPUS_OUT")
        if out:
            Path(out).write_text(table + "\n", encoding="utf-8")

        assert re.search(r"^rm x", table, re.M)
