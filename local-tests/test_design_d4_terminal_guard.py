"""D4 (R4): the verifier thread's terminal guard blocks every mutating command, allows read-only ones.

Dangerous commands are judged by the one central detector (``detect_dangerous_command``), not by a
private regex. The corpus is behaviour data: 20 mutating and 10 read-only commands.
"""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor

import pytest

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

# R1: a permitted command name with an option, operand or shell form that writes or starts a program.
WRITES_THROUGH_A_READ_COMMAND = [
    # an option names an output file or a program
    "sort -o t f", "sort -ot f", "sort -uo t f", "sort f -o t", "sort --output=t f", "sort --outp=t f",
    "sort --output t f", "sort --compress-program=sh f", "sort --compress-prog sh f", "sort -T d f",
    "sort '-o' t f", 'sort "--output=t" f', "sort -\\o t f", "sort --files0-from=l",
    "find . -fprint0 t", "find . -fprint t", "find . -fls t", "find . '-delete'", "find . -exec rm {} +",
    "find . -ok rm x", "find -files0-from l", "find . -name x -o -delete",
    "rg --pre sh x", "rg --pre=sh x", "rg --hostname-bin=sh x", "rg -z x", "rg --search-zip x",
    "file -C -m magic", "file --compile -m magic", "file -bC", "file -z f",
    "date -s 2020-01-01", "date --set=2020-01-01", "date --se=2020-01-01", "date -us 2020-01-01",
    "date 010100002020", "date -f l",
    "tail -f f", "tail --follow f", "tail -F f", "diff --output=t a b", "jq -f p f", "jq --from-file p f",
    "column -o t f", "printf -v PATH x", "wc --files0-from=l", "du --files0-from=l",
    "which -x y", "true x y", "whoami x", "test -f x -a", "python3 x.py", "python3 -Vc x", "python --version x",
    # an operand is the output file
    "uniq in out", "uniq -c in out", "uniq -- in out", "sort f | uniq - out",
    # git
    "git diff --output=t", "git diff --outpu=t", "git diff --output t", "git log --output=t", "git show --output=t",
    "git grep -O x", "git grep -Osh x", "git grep -nOsh x", "git grep --open-files-in-pager=sh x",
    "git diff --ext-diff", "git log -p --ext-diff", "git show --ext-diff", "git diff --textconv", "git show --textconv",
    "git grep --textconv x", "git blame --textconv f", "git cat-file --textconv HEAD:f", "git cat-file --filters HEAD:f",
    "git -c core.pager=sh log", "git -C d status", "git --git-dir=d log", "git -p log", "git --exec-path=d status",
    "git rev-parse --parseopt", "git branch x", "git describe --dirty", "git blame --contents x f",
    "git shortlog --output=t HEAD", "git log $'--output=t'", "git show-ref --exclude-existing",
    # sqlite3
    'sqlite3 db ".shell touch t"', "sqlite3 db '.output t' 'select 1'", "sqlite3 db ' .shell touch t'",
    "sqlite3 db \"select 1;\n.shell touch t\"", "sqlite3 db \"select writefile('t','x')\"",
    "sqlite3 db \"select WriteFile ('t','x')\"", "sqlite3 db \"select \"\"writefile\"\"('t','x')\"",
    "sqlite3 db \"select edit('x','sh')\"", "sqlite3 db \"select load_extension('x')\"",
    "sqlite3 db \"vacuum into 't'\"", "sqlite3 db \"attach 't' as t\"", "sqlite3 db 'select 1; vacuum'",
    "sqlite3 -cmd '.shell touch t' db 'select 1'", "sqlite3 -init s db 'select 1'", "sqlite3 --init s db 'select 1'",
    "sqlite3 db", "sqlite3 db 'with x as (select 1) insert into t select * from x'",
    "sqlite3 db \"select fts3_tokenizer('x', y)\"", "sqlite3 '|sh' 'select 1'", "sqlite3 db < s",
    # the shell runs a different command than the text shows
    "sort {-o,t} f", "sort f {-o,t}", "sort $X f", 'sort "$X" f', "cat ${X:=y}", 'cat "$(touch t)"', "cat `touch t`",
    'cat "`touch t`"', "cat <(touch t)", "cat f >(touch t)", "cat <> t", "cat << E\nx\nE", "cat <<< x",
    "cat f # '\ntouch t #'", "cat f #\ntouch t", "PATH=. cat f", "GIT_EXTERNAL_DIFF=sh git diff",
    "cat f \\\n| tee t", "cat f\ntouch t", "cat f\rtouch t", "sort -*", "sort *", "uniq *", "find *", "git diff *",
    "sort ?o t", "sort [-]o t", "sort ~+", "cat 'a", 'cat "a', "cat a\\", "cat $'a'", 'cat $"a"',
    "(touch t)", "( cat f )", "{ cat f; }", "! touch t", "cat f; touch t", "cat f & touch t", "cat f |& tee t",
    "cat f &", "cat f &&", "| cat f", "cat f ;; cat g", "if true; then touch t; fi", "cat() { touch t; }",
    "\\touch t", "'touch' t", "ca't' f; tou'ch' t", "./cat f", "/tmp/cat f",
    # redirections
    "cat f > t", "cat f >> t", "cat f >| t", "cat f &> t", "cat f >& t", "cat f 2> t", "cat f 2>t", "cat f>t",
    "cat f >/dev/null/../t", "cat f > /dev/nullx", "cat f >/dev/null'x'", "cat f > /dev/sda", "cat f 2>&1x",
    "cat f 1<>t", "echo x >&2t", "cat f {fd}>t", 'cat f > "t"',
    "printf '%n' PATH", "printf '%5n' PATH", "test -v 'a[$(touch t)]'", "[ -v 'a[1]' ]", "[ -f x", "git log --show-signature",
    "git log --format=%G?", "git log '--output' t", "find . -name *", "find . -name x *", "find . -newerXX y", "uniq in -c",
    "uniq a*", "tr a b c", "sort -k '-o' t", "sort -k -ot f", "sort -t* f", "rg x *", "file *", "date '+%F' 0101", "sort \"\"* f",
    "sqlite3 db 'select 1' '.shell x'", "sqlite3 db 'select 1 -- x'", "sqlite3 db \"select 'writefile'('a','b')\"",
    "sqlite3 db 'select [writefile](1,2)'", "sqlite3 db 'select readfile(1)'", "sqlite3 -safe -cmd x db 'select 1'",
    "sqlite3 db 'explain delete from t'", "sqlite3 .shell 'select 1'", "sort -- -o t && rm x", "cat\x00f", "cat f;;", "&& cat f",
    "cat f |", "|", "", "  ", ";", "time cat f", "command rm x", "exec rm x", "eval 'rm x'", ". ./x", "source x", "cat f \\\nrm x",
    "git diff -O f", "git log -Of", "git rev-list --use-bitmap-index HEAD", "git log --stdin", "git status -x", "git show --remerge-diff",
    "diff -l a b", "diff --paginate a b", "ls\u2028; rm x", "cat f >/dev/null&touch t", "cat f 2>&1&touch t", "cat f 2>&12",
    "cat f 12>/dev/null >t", "cat f >/dev/null>t", "jq -L d . f", "git grep --no-index -O x",
    "git log --format=%+G?", "git log --format=%-GS", "git show '--format=% GK'", "git log --pretty=format:%h%+GG",
    # N2: the forms that the repair permits, with a write or a program in them
    'cat "$HOME/x"', 'cat "$(touch t)$"', 'cat "a$b"', 'grep "$\'x\'" f', 'cat "$[1]"', "cat < $X", "cat < $(touch t)",
    "cat < <(touch t)", "cat 3<f", "cat a<f", "cat <&3", "cat <", "cat < ; touch t", "cat < *.txt",
    "cat < /dev/tcp/h/1", 'cat < "/dev/tcp/h/1"', "cat < /dev/udp/h/1", "< f touch t", "cat < f > t", "cat < f >t",
    "sh < f", "python3 < f", "sqlite3 db < f", "sort -o $? f", "cat $?", "printf $?", "echo $? > t",
    "echo $?x$(touch t)", "$? f", "git --no-pager -c core.pager=x log", "git --no-pager --no-pager log",
    "git --no-pager push", "git --no-pager", "git --no-pager diff --output=t", "sqlite3 db '.shell touch t'",
    "sqlite3 db '.output t'", "sqlite3 db '.once t'", "sqlite3 db '.tables; .shell x'", "sqlite3 db .import",
    "sqlite3 db .read", "sqlite3 db .dump", 'sqlite3 db "select load_extension(a) from t"',
    "sqlite3 db \"with t(a) as (select writefile('x','y')) select a from t\"",
    "sqlite3 db \"with t(writefile('x','y')) as (select 1) select 1\"", "sqlite3 db '.tables\n.shell touch t'",
    "cat < f\ntouch t",
    # G23 probe: stdin for a command with its own rule, which can run what it reads
    "sqlite3 db .tables < f", "python3 --version < f",
]
USUAL_READS = [
    "grep 'a|b' f", "sort -k2 -n f | uniq -c | head -n 5", "git log --oneline -5", "git diff --stat A..B",
    "git show HEAD:file", "grep -rn x .", "rg -n x", "find . -type f -name '*.py' -newer y", "jq .a f",
    "stat -c %s f", "ls -la 2>/dev/null", "cat a && wc -l b", "test -f x",
    "grep -E '^(a|b)$' f", 'grep -c "a > b" f', "grep -rn --include='*.py' 'def x' src", "grep -A3 -B 2 x f",
    "grep -rl x a b 2>/dev/null | sort | head -20", "egrep -i 'a;b' f", "fgrep -q x f", "grep x *.py", "grep '$HOME' f",
    "rg -n --glob '*.py' 'foo\\(' src", "rg -l -t py x src", "rg -i -C 3 'a b' .",
    "find src -maxdepth 2 -name '*.md' -print0", "find . \\( -name a -o -name b \\) -not -path './x/*'",
    "find . -mmin -5 -size +1k -printf '%p\\n'", "head -c 100 f", "head -n5 f", "tail -n 20 f", "tail -20 f",
    "tail -n +5 f", "wc -c f", "wc -l a b c", "ls", "ls -lah --time-style=full-iso d",
    "ls -1 *.txt", "ls -ld d 2>&1", "stat f", "stat --format='%a %U' f", "file f", "file -b --mime-type f",
    "du -sh .", "du -h --max-depth=1 d", "df -h", "pwd", "echo done", "echo 'a > b'", "printf '%s\\n' a",
    "sort -u f", "sort -t, -k1,1 -rn f", "sort -t ',' -k 2 f", "cut -d: -f1 f", "cut -d ' ' -f 2- f", "cat f | tr a-z A-Z",
    "tr -d '\\n'", "diff -u a b", "diff -rq a b", "cmp a b", "cmp -s a b && echo same || echo different",
    "basename a/b .py", "dirname a/b", "realpath a", "readlink -f a", "which git", "whoami", "date", "date +%s",
    "date -u '+%Y-%m-%d %H:%M'", "date -d yesterday +%F", "[ -s f ]", "[ -d d ] && ls d", "test ! -e f",
    'test "a" = "b" || echo no', "nl -ba f", "tac f", "column -t f", "jq -r '.a[] | .b' f", "jq -e '.a > 1' f",
    "jq --arg x 1 '.a == $x' f", "sqlite3 db 'select count(*) from t where a > 1;'", "sqlite3 -readonly db \"SELECT a FROM t\"",
    "sqlite3 -header -csv db 'with x as (select 1) select * from x'", "sqlite3 db \"select replace(a,'x','y') from t\"",
    "git status --short", "git status -sb", "git diff", "git diff HEAD~1 -- a.py", "git diff --name-only main...HEAD",
    "git diff --cached --name-status", "git log -n 3 --format='%h %s'", "git log -p -1 -- f", "git log --since=yesterday --stat",
    "git show --stat HEAD", "git show -s --format=%H", "git blame -L 1,5 f", "git rev-parse HEAD",
    "git rev-parse --abbrev-ref HEAD", "git ls-files", "git ls-files '*.py' | wc -l", "git ls-tree -r --name-only HEAD",
    "git cat-file -p HEAD", "git describe --tags --always", "git shortlog -sn HEAD", "git grep -n 'x y' -- src",
    "git rev-list --count HEAD", "git show-ref --heads", "cat a; cat b", "cat a\ncat b", "cat 'a b' >/dev/null 2>&1",
    "sort -- *.txt", "sort ./*.txt", "cat ~/x", "cat f>/dev/null", "cat f&>/dev/null", "cat f 1>&2", "cat a;\ncat b\n", "tail -n 5 *.log",
    "jq .a *.json", "git diff HEAD -- *.py", "grep -e -x f", "sqlite3 db \"select name from pragma_table_info('t')\"",
    "sqlite3 db \"select count(*) from t where a in ('x','y') group by b;\"", "find . -newermt '2026-12-24' -type f",
    "grep -c x f || true", "ls -la | grep x", "sqlite3 db \"select 'a;b', 'drop' from t\"", "sort -- -o f",
    "git log --format=%h%x09%an", "git log --format=%+s", "git log '--format=%h Grund'",
    # N2: a literal ``$`` in double quotes, input redirection, ``$?`` for echo, ``git --no-pager``, sqlite3 dot commands
    'grep -n "foo$" f', 'grep -E "^(a|b)$" f', 'grep -E "a$|b" f', 'rg "end$" src', "wc -l < f", "wc -l <f",
    "tr a b < f", 'sort < "a b" | head', "cat < /dev/null", "test -f x; echo $?", 'cmp -s a b; echo "rc=$?"',
    "git --no-pager log -3", "git --no-pager diff --stat", "sqlite3 db .tables", "sqlite3 db '.schema t'",
    "sqlite3 -readonly db .indexes", "sqlite3 db 'with t(a) as (select 1) select a from t'",
    "sqlite3 db 'with t(a, b) as (select 1, 2) select a from t'",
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


@pytest.mark.parametrize("command", WRITES_THROUGH_A_READ_COMMAND)
def test_r1_guard_refuses_a_write_through_a_read_command(command):
    assert _guard_blocks(command)


@pytest.mark.parametrize("command", USUAL_READS)
def test_r1_guard_permits_the_usual_reads_of_a_verifier(command):
    assert not _guard_blocks(command)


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
