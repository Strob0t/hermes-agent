# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the local patch for finding 07e8dfe527ed: Chain-of-Note hint and relevant-turns read mode.

The patch adds two opt-in keys, both false by default:
 - ``memory.session_search_relevant_turns``: the ``session_search`` schema gets an optional string
   ``focus``; ``session_id`` + ``focus`` returns ``mode="relevant_turns"``: the turns (one user message and
   the messages after it) that share the most ``focus`` keywords, top 15, in chronological order, with ids.
 - ``memory.chain_of_note_hint``: ``build_memory_context_block`` adds a note-then-answer instruction
   inside the fence when the recalled context is longer than 1500 chars or has 3 or more paragraph breaks.
The tests show:
 - with both keys off, the schema has no ``focus``, a read with ``focus`` equals the read without it,
   and a long context block equals the block built without the hint;
 - with the turn key on, 2 of 4 topic turns that match ``focus`` come back in order with message ids,
   no match gives 0 turns and a message, and an unknown session gives the not-found error;
 - with the hint key on, a long context gets the instruction and a short one does not.
Each test uses its own temporary HERMES_HOME; nothing is written to ``~/.hermes/``.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from persistence.conversation.messages import NewMessage
from persistence.conversation.sessions import NewSession
from persistence_assembly import open_persistence, profile_scope

from agent import memory_context
import tools.session_search_tool
from tools.registry import registry

SID = "turns-1"
TOPICS = (
    ("how do I tune postgres vacuum settings", "set autovacuum scale factor lower for big tables"),
    ("explain sourdough starter feeding schedule", "feed the starter daily with equal flour and water"),
    ("debug kubernetes ingress timeout errors", "raise the proxy read timeout on the ingress"),
    ("plan hiking trip in the alps", "pack layers and check the weather in the valley"),
)


def _long_context():
    return "\n\n".join(f"- fact {i}: " + "recalled detail " * 12 for i in range(12))


class HomeCase(unittest.TestCase):
    """Temp HERMES_HOME with an optional config.yaml; restores the environment after each test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        self._old_env = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = str(self.home)
        token = set_hermes_home_override(self.home)  # health: allow HX016 -- test pins the home override directly to isolate state
        self.addCleanup(reset_hermes_home_override, token)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self._old_env is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self._old_env

    def set_memory(self, **keys):
        lines = ["memory:"] + [f"  {k}: {'true' if v else 'false'}" for k, v in keys.items()]
        (self.home / "config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def seed(self):
        store = open_persistence(profile_scope(home=self.home), eager=True)
        try:
            store.sessions.create(NewSession(session_id=SID, source="cli"))
            self.ids = []
            for question, answer in TOPICS:
                for role, text in (("user", question), ("assistant", answer)):
                    self.ids.append(store.messages.append(SID, NewMessage.from_live({"role": role, "content": text})))
        finally:
            store.close()

    def call(self, **args):
        return json.loads(registry.get_entry("session_search").handler(args))

    def schema_props(self):
        return registry.definition_for("session_search")["function"]["parameters"]["properties"]


class KeysOffTest(HomeCase):
    def test_schema_has_no_focus(self):
        self.assertNotIn("focus", self.schema_props())

    def test_focus_is_ignored_in_read(self):
        self.seed()
        plain = self.call(session_id=SID)
        focused = self.call(session_id=SID, focus="kubernetes ingress")
        self.assertTrue(plain["success"])
        self.assertEqual(plain["mode"], "read")
        self.assertEqual(plain, focused)

    def test_context_block_unchanged_for_long_context(self):
        context = _long_context()
        self.set_memory(chain_of_note_hint=False)
        off = memory_context.build_memory_context_block(context)
        self.assertNotIn("Instruction", off)
        self.assertTrue(off.startswith("<memory-context>\n") and off.endswith("\n</memory-context>"))


class RelevantTurnsTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.set_memory(session_search_relevant_turns=True)

    def test_schema_has_optional_string_focus(self):
        props = self.schema_props()
        self.assertEqual(props["focus"]["type"], "string")
        required = registry.definition_for("session_search")["function"]["parameters"]["required"]
        self.assertNotIn("focus", required)

    def test_matching_turns_in_chronological_order_with_ids(self):
        self.seed()
        result = self.call(session_id=SID, focus="Kubernetes ingress, and the postgres vacuum")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["mode"], "relevant_turns")
        self.assertEqual(result["session_id"], SID)
        self.assertEqual((result["turn_count"], result["returned_turns"]), (4, 2))
        for key in ("link", "session_meta"):
            self.assertIn(key, result)
        texts = [[m["content"] for m in turn] for turn in result["turns"]]
        self.assertEqual(texts, [[TOPICS[0][0], TOPICS[0][1]], [TOPICS[2][0], TOPICS[2][1]]])
        returned_ids = [m["id"] for turn in result["turns"] for m in turn]
        self.assertEqual(returned_ids, [self.ids[0], self.ids[1], self.ids[4], self.ids[5]])

    def test_no_match_gives_zero_turns_and_message(self):
        self.seed()
        result = self.call(session_id=SID, focus="quantum chromodynamics")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["mode"], "relevant_turns")
        self.assertEqual((result["turn_count"], result["returned_turns"]), (4, 0))
        self.assertEqual(result["turns"], [])
        self.assertTrue(result["message"])

    def test_unknown_session_is_not_found(self):
        self.seed()
        result = self.call(session_id="no-such-session", focus="kubernetes ingress")
        self.assertFalse(result["success"])
        self.assertIn("not found", result["error"])


class ChainOfNoteTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.set_memory(chain_of_note_hint=True)

    def test_long_context_gets_instruction_inside_fence(self):
        block = memory_context.build_memory_context_block(_long_context())
        self.assertIn("[Instruction:", block)
        self.assertLess(block.index("[Instruction:"), block.index("</memory-context>"))
        self.assertTrue(block.endswith("</memory-context>"))

    def test_many_paragraph_breaks_get_instruction(self):
        block = memory_context.build_memory_context_block("a\n\nb\n\nc\n\nd")
        self.assertIn("[Instruction:", block)

    def test_short_context_has_no_instruction(self):
        block = memory_context.build_memory_context_block("- likes tea\n\n- uses vim")
        self.assertNotIn("[Instruction:", block)


if __name__ == "__main__":
    unittest.main()
