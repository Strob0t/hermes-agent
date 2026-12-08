"""Tests of the local kanban slim-show patch (opt-in ``kanban.slim_show``).

The patch adds a trimmed ``kanban_show`` payload (``_slim_show_payload``, ``_slim_runs``,
``_slim_events``, ``_strip_context_sections``), a ``full`` flag in the tool schema and a changed
worker guidance line in the system prompt. All of it is OFF by default and read once per process.
The tests show:
 - with the default config (key off) the show payload, the tool schema and the worker guidance
   are the full ones: ``task.body``, all runs, all event kinds, no ``slim`` key, no ``full`` flag;
 - with the key on, 10 runs give at most 3 plus the run with the last handoff, rate-limited runs
   become 1 count, and events are lifecycle kinds only;
 - with the key on, ``full=true`` gives the full payload;
 - with the key on, the schema has the ``full`` flag and the guidance names the trimmed view;
 - a duplicated worker_context section is removed once, a look-alike in the body stays.
Each case runs in a child process with its own temp HERMES_HOME (the key is cached per process);
nothing is written to ``~/.hermes/``.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HELPER = textwrap.dedent(
    """
    import json, sys
    from hermes_cli import kanban_db as kb
    import hermes_cli.kanban_db_connect as kc
    import tools.kanban_tools as kt
    from tools.kanban_tools_schemas import KANBAN_SHOW_SCHEMA
    from agent import prompt_builder as pb

    kc.init_db()
    conn = kc.connect()
    tid = kb.create_task(conn, title="t", body="THE-BODY", assignee="w")
    now = 1_700_000_000
    for i in range(10):
        outcome = "rate_limited" if i in (2, 3, 4) else "completed"
        summary = "handoff" if i == 1 else ""
        conn.execute(
            "INSERT INTO task_runs (task_id, profile, status, started_at, ended_at, outcome, summary) "
            "VALUES (?, 'w', 'done', ?, ?, ?, ?)", (tid, now + i, now + i + 1, outcome, summary))
    kinds = ["heartbeat"] * 20 + ["blocked", "unblocked"] + ["heartbeat"] * 60 + ["completed"]
    for i, k in enumerate(kinds):
        conn.execute("INSERT INTO task_events (task_id, kind, created_at) VALUES (?, ?, ?)",
                     (tid, k, now + i))
    conn.commit()
    conn.close()
    show = json.loads(kt._handle_show({"task_id": tid}))
    full = json.loads(kt._handle_show({"task_id": tid, "full": True}))
    schema = kt.registry.get_schema("kanban_show")
    guidance = pb.kanban_worker_guidance() if hasattr(pb, "kanban_worker_guidance") else pb.KANBAN_GUIDANCE
    json.dump({"show": show, "full": full, "schema": schema,
               "base_schema": KANBAN_SHOW_SCHEMA,
               "guidance_is_base": guidance == pb.KANBAN_GUIDANCE,
               "guidance": guidance}, sys.stdout)
    """
)

STRIP_HELPER = textwrap.dedent(
    """
    import json, sys
    from tools.kanban_tools import _strip_context_sections
    args = json.loads(sys.stdin.read())
    json.dump(_strip_context_sections(args["text"], frozenset(args["headings"])), sys.stdout)
    """
)


def _env(home):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_KANBAN")}
    env.update(HERMES_HOME=home, PYTHONPATH=os.environ.get("PYTHONPATH") or str(ROOT))
    return env


def run_case(slim):
    with tempfile.TemporaryDirectory() as home:
        cfg = "kanban:\n  slim_show: true\n" if slim else ""
        Path(home, "config.yaml").write_text(cfg, encoding="utf-8")
        res = subprocess.run([sys.executable, "-c", HELPER], env=_env(home), cwd=home,
                             capture_output=True, text=True, timeout=300, check=False)
        if res.returncode != 0:
            raise AssertionError(res.stderr[-2000:])
        return json.loads(res.stdout)


def strip_sections(text, headings):
    with tempfile.TemporaryDirectory() as home:
        res = subprocess.run([sys.executable, "-c", STRIP_HELPER], env=_env(home), cwd=home,
                             input=json.dumps({"text": text, "headings": headings}),
                             capture_output=True, text=True, timeout=300, check=False)
        if res.returncode != 0:
            raise AssertionError(res.stderr[-2000:])
        return json.loads(res.stdout)


class DefaultOffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_case(False)

    def test_show_payload_is_full(self):
        show = self.out["show"]
        self.assertNotIn("slim", show)
        self.assertEqual(show["task"]["body"], "THE-BODY")
        self.assertEqual(len(show["runs"]), 10)
        self.assertIn("heartbeat", {e["kind"] for e in show["events"]})
        self.assertIn("error", self.out["full"])
        self.assertIn("full", self.out["full"]["error"])

    def test_schema_and_guidance_equal_base(self):
        self.assertEqual(self.out["schema"], self.out["base_schema"])
        self.assertNotIn("full", self.out["schema"]["parameters"]["properties"])
        self.assertTrue(self.out["guidance_is_base"])


class SlimOnTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_case(True)

    def test_runs_are_trimmed(self):
        show = self.out["show"]
        runs = show["runs"]
        self.assertLessEqual(len(runs), 4)
        self.assertIn("handoff", [r["summary"] for r in runs])
        self.assertNotIn("rate_limited", [r["outcome"] for r in runs])
        self.assertEqual(show["slim"]["runs_total"], 10)
        self.assertEqual(show["slim"]["rate_limited"], "3 Laeufe rate_limited, 0 Calls")

    def test_events_are_lifecycle_only(self):
        kinds = [e["kind"] for e in self.out["show"]["events"]]
        self.assertEqual(kinds, ["blocked", "unblocked", "completed"])

    def test_body_is_not_repeated(self):
        show = self.out["show"]
        self.assertNotIn("body", show["task"])
        self.assertIn("THE-BODY", show["worker_context"])

    def test_full_true_gives_full_payload(self):
        full = self.out["full"]
        self.assertNotIn("slim", full)
        self.assertEqual(len(full["runs"]), 10)
        self.assertEqual(full["task"]["body"], "THE-BODY")
        self.assertIn("heartbeat", {e["kind"] for e in full["events"]})

    def test_schema_has_full_flag_and_guidance_changes(self):
        props = self.out["schema"]["parameters"]["properties"]
        self.assertEqual(props["full"]["type"], "boolean")
        self.assertFalse(self.out["guidance_is_base"])
        self.assertIn("full=true", self.out["guidance"])


class StripSectionsTest(unittest.TestCase):
    ATTEMPTS = "## Prior attempts on this task\n\n### Attempt 1\nx\n\n"
    COMMENTS = "## Comment thread\n\ncomment from worker `w`: hi\n\n"

    def test_real_sections_removed(self):
        text = "# Task\n\n" + self.ATTEMPTS + self.COMMENTS + "## Other\n\nkeep\n"
        out = strip_sections(text, ["## Prior attempts on this task", "## Comment thread"])
        self.assertNotIn("Attempt 1", out)
        self.assertNotIn("comment from worker", out)
        self.assertIn("## Other\n\nkeep", out)

    def test_duplicate_section_removed_once(self):
        text = "# Task\n\n" + self.COMMENTS + self.COMMENTS
        out = strip_sections(text, ["## Comment thread"])
        self.assertEqual(out.count("## Comment thread"), 1)

    def test_lookalike_in_body_stays(self):
        text = "## Body\n\n## Comment thread\nnot a real one\n\n" + self.COMMENTS
        out = strip_sections(text, ["## Comment thread"])
        self.assertIn("not a real one", out)
        self.assertNotIn("comment from worker", out)


if __name__ == "__main__":
    unittest.main()
