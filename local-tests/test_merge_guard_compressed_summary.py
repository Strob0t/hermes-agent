"""Tests of the merge guard for compressed-summary user rows (findings 13e67eb236fe, efff2fc6c8bd).

Context compression writes its summary as a user row flagged ``_compressed_summary``. That row is
a structural anchor, so the two user-merge passes must never weld it to an adjacent user row:
 - the pre-call sanitizer ``agent.agent_runtime_helpers.drop_thinking_only_and_merge_users``;
 - the repair pass ``_merge_consecutive_users`` (via ``session_rules.turns.repair_message_sequence``).
The tests show:
 - 2 adjacent plain user rows still merge in both passes;
 - a ``_compressed_summary`` user row next to a plain user row stays a separate row in both passes,
   in either order;
 - the ``_compressed_summary`` flag and the row contents survive unchanged.
"""
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agent.agent_runtime_helpers import drop_thinking_only_and_merge_users
from session_rules.turns import repair_message_sequence

SUMMARY = "Earlier conversation was summarized: the user set up a backup job."
PROMPT = "Now check if the job ran."


class _Agent:
    """repair_message_sequence takes an agent argument but reads no attribute from it."""


class _TempHome(unittest.TestCase):
    """Own HERMES_HOME per test. Hermes points TMPDIR at HERMES_HOME/cache/scratch, so the env and
    the tempfile cache are restored before the home is removed."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        tmp = patch.object(tempfile, "tempdir", tempfile.tempdir)
        tmp.start()
        self.addCleanup(tmp.stop)
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)


def _summary_row():
    return {"role": "user", "content": SUMMARY, "_compressed_summary": True}


def _plain_row(text=PROMPT):
    return {"role": "user", "content": text}


class SanitizerMergeTest(_TempHome):
    def test_plain_user_rows_still_merge(self):
        msgs = [{"role": "system", "content": "sys"}, _plain_row("a"), _plain_row("b")]
        out = drop_thinking_only_and_merge_users(msgs)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1]["content"], "a\n\nb")

    def test_summary_then_plain_stays_separate(self):
        msgs = [{"role": "system", "content": "sys"}, _summary_row(), _plain_row()]
        out = drop_thinking_only_and_merge_users(msgs)
        self.assertEqual([m["content"] for m in out[1:]], [SUMMARY, PROMPT])
        self.assertTrue(out[1].get("_compressed_summary"))
        self.assertNotIn("_compressed_summary", out[2])

    def test_plain_then_summary_stays_separate(self):
        msgs = [{"role": "system", "content": "sys"}, _plain_row(), _summary_row()]
        out = drop_thinking_only_and_merge_users(msgs)
        self.assertEqual([m["content"] for m in out[1:]], [PROMPT, SUMMARY])
        self.assertTrue(out[2].get("_compressed_summary"))

    def test_two_summary_rows_stay_separate(self):
        msgs = [{"role": "system", "content": "sys"}, _summary_row(), _summary_row()]
        out = drop_thinking_only_and_merge_users(msgs)
        self.assertEqual([m["content"] for m in out[1:]], [SUMMARY, SUMMARY])
        self.assertTrue(all(m.get("_compressed_summary") for m in out[1:]))

    def test_falsy_summary_flag_still_merges(self):
        msgs = [{"role": "system", "content": "sys"}, {**_plain_row("a"), "_compressed_summary": False}, _plain_row("b")]
        out = drop_thinking_only_and_merge_users(msgs)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1]["content"], "a\n\nb")


class RepairMergeTest(_TempHome):
    def test_plain_user_rows_still_merge(self):
        msgs = [{"role": "system", "content": "sys"}, _plain_row("a"), _plain_row("b")]
        repairs = repair_message_sequence(_Agent(), msgs)
        self.assertGreaterEqual(repairs, 1)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[1]["content"], "a\n\nb")

    def test_summary_then_plain_stays_separate(self):
        msgs = [{"role": "system", "content": "sys"}, _summary_row(), _plain_row()]
        repair_message_sequence(_Agent(), msgs)
        self.assertEqual([m["content"] for m in msgs[1:]], [SUMMARY, PROMPT])
        self.assertTrue(msgs[1].get("_compressed_summary"))

    def test_plain_then_summary_stays_separate(self):
        msgs = [{"role": "system", "content": "sys"}, _plain_row(), _summary_row()]
        repair_message_sequence(_Agent(), msgs)
        self.assertEqual([m["content"] for m in msgs[1:]], [PROMPT, SUMMARY])
        self.assertTrue(msgs[2].get("_compressed_summary"))

    def test_two_summary_rows_stay_separate(self):
        msgs = [{"role": "system", "content": "sys"}, _summary_row(), _summary_row()]
        repair_message_sequence(_Agent(), msgs)
        self.assertEqual([m["content"] for m in msgs[1:]], [SUMMARY, SUMMARY])
        self.assertTrue(all(m.get("_compressed_summary") for m in msgs[1:]))

    def test_falsy_summary_flag_still_merges(self):
        msgs = [{"role": "system", "content": "sys"}, {**_plain_row("a"), "_compressed_summary": False}, _plain_row("b")]
        repair_message_sequence(_Agent(), msgs)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[1]["content"], "a\n\nb")


if __name__ == "__main__":
    unittest.main()
