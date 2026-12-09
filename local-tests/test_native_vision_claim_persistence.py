# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the native-vision claim persistence fix (tools/vision_tools.py), run in the image build.

``_build_native_vision_tool_result`` tells the model "you can see it natively now". A session rebuilt
from the store (gateway restart, resume) keeps only text, with ``[screenshot]`` where the pixels were,
so a later-turn model trusted the stale claim. The fix adds a later-turn correction (call
vision_analyze again) to the text part and to ``text_summary``. The tests show:
 - the text part and ``text_summary`` both carry the correction sentence;
 - the image part is unchanged and the envelope keeps its shape (question, scale note, meta);
 - current consumers still accept the result: the durable DB projection keeps the correction,
   the Anthropic converter still sends text + image blocks, and the context compressor still
   strips the image to the summary.
"""
import os
import shutil
import tempfile
import unittest

from agent.anthropic_message_convert import _tool_result_content
from agent.context_compressor import _strip_images_from_tool_msg
from session_rules.turns import _durable_content
from tools.vision_tools import _build_native_vision_tool_result

DATA_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
CORRECTION = "call vision_analyze again to re-view it"


class NativeVisionClaimPersistenceTest(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.mkdtemp(prefix="hermes-home-")
        self._old_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = self._home

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self._old_home
        shutil.rmtree(self._home, ignore_errors=True)

    def _result(self, question="What is in the image?", scale_note=None):
        return _build_native_vision_tool_result(
            "https://example.com/cat.png", question, DATA_URL, 2048, scale_note=scale_note)

    def test_text_part_carries_later_turn_correction(self):
        text = self._result()["content"][0]["text"]
        self.assertIn("you can see it natively now", text)
        self.assertIn("[screenshot] placeholder", text)
        self.assertIn(CORRECTION, text)

    def test_text_summary_carries_later_turn_correction(self):
        summary = self._result()["text_summary"]
        self.assertIn("2.0 KB", summary)
        self.assertIn("without the image attached", summary)
        self.assertIn(CORRECTION, summary)

    def test_image_part_and_envelope_unchanged(self):
        env = self._result(question="  Count the cats  ", scale_note="downscaled 50%")
        self.assertIs(env["_multimodal"], True)
        self.assertEqual(len(env["content"]), 2)
        self.assertEqual(env["content"][1], {"type": "image_url", "image_url": {"url": DATA_URL}})
        text = env["content"][0]["text"]
        self.assertTrue(text.endswith("Question: Count the cats\n\nNote: downscaled 50%"))
        self.assertEqual(env["meta"], {
            "image_url": "https://example.com/cat.png", "size_bytes": 2048, "native_vision": True})

    def test_durable_projection_keeps_correction(self):
        persisted = _durable_content(self._result())
        self.assertIsInstance(persisted, str)
        self.assertIn(CORRECTION, persisted)
        self.assertNotIn("base64", persisted)

    def test_anthropic_converter_still_sends_text_and_image(self):
        blocks = _tool_result_content({"role": "tool", "content": self._result()})
        self.assertIsInstance(blocks, list)
        types = [b.get("type") for b in blocks]
        self.assertIn("text", types)
        self.assertIn("image", types)
        text = next(b["text"] for b in blocks if b.get("type") == "text")
        self.assertIn(CORRECTION, text)

    def test_compressor_strip_keeps_summary_text(self):
        stripped = _strip_images_from_tool_msg(
            {"role": "tool", "tool_call_id": "c1", "content": self._result()})
        self.assertIsNotNone(stripped)
        self.assertIsInstance(stripped["content"], str)
        self.assertTrue(stripped["content"].startswith("[screenshot removed] Image attached natively"))
        self.assertNotIn("base64", stripped["content"])


if __name__ == "__main__":
    unittest.main()
