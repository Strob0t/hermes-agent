# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the local port of finding 361330d67462 (stream-unsupported word match), run in the image build.

The patch replaces the substring test ``"stream" in err and "not supported" in err`` with
``_says_stream_unsupported`` in ``agent/anthropic_adapter.py``: "stream" (or "streaming",
"streams", "event-stream", "text/event-stream") must stand as a whole word. Both
``_is_stream_unavailable_error`` and ``_StreamingCall._maybe_disable_streaming`` use it, so an
error such as "upstream ... not supported" is no longer taken as a provider that cannot stream.
The tests show:
 - "streaming is not supported" and "text/event-stream not supported" match;
 - "upstream not supported" and "livestreamer not supported" do not match;
 - ``_maybe_disable_streaming`` turns streaming off only for a match.
"""
import os
import tempfile
import types
import unittest
from unittest.mock import patch

import agent.anthropic_adapter as aa
from agent.chat_completion_helpers import _StreamingCall

MATCH = ("Streaming is not supported for this model", "text/event-stream not supported")
NO_MATCH = ("upstream said: tool_choice is not supported", "livestreamer not supported")


class _HomeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = patch.dict(os.environ, {"HERMES_HOME": self._tmp.name})
        p.start()
        self.addCleanup(p.stop)


class SaysStreamUnsupportedTest(_HomeCase):
    def test_stream_word_matches(self):
        for msg in MATCH:
            with self.subTest(msg=msg):
                self.assertTrue(aa._says_stream_unsupported(msg.lower()))
                self.assertTrue(aa._is_stream_unavailable_error(Exception(msg)))

    def test_stream_inside_other_word_does_not_match(self):
        for msg in NO_MATCH:
            with self.subTest(msg=msg):
                self.assertFalse(aa._says_stream_unsupported(msg.lower()))
                self.assertFalse(aa._is_stream_unavailable_error(Exception(msg)))

    def test_needs_not_supported(self):
        self.assertFalse(aa._says_stream_unsupported("stream closed"))


class MaybeDisableStreamingTest(_HomeCase):
    def _call(self, msg):
        printed = []
        agent = types.SimpleNamespace(
            api_mode="anthropic_messages", provider="anthropic", model="m", base_url="",
            _disable_streaming=False,
            _safe_print=lambda text, **kw: printed.append(text),
            _emit_warning=lambda text: printed.append(text),
        )
        _StreamingCall._maybe_disable_streaming(types.SimpleNamespace(agent=agent), Exception(msg))
        return agent, printed

    def test_match_disables_streaming(self):
        for msg in MATCH:
            with self.subTest(msg=msg):
                agent, printed = self._call(msg)
                self.assertTrue(agent._disable_streaming)
                self.assertIn("Streaming is not supported", printed[0])

    def test_no_match_keeps_streaming(self):
        for msg in NO_MATCH:
            with self.subTest(msg=msg):
                agent, printed = self._call(msg)
                self.assertFalse(agent._disable_streaming)
                self.assertEqual(printed, [])


if __name__ == "__main__":
    unittest.main()
