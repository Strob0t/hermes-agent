"""Tests of the local DSML tool-call scrubber patch (finding ea23b2254319), run in the image build.

Some providers send tool calls as text (DeepSeek DSML ``<|DSML|tool_calls> ... </tool_calls>``) when
their tool parser misses a call. The patch adds ``agent/tool_call_scrubber.py`` and feeds stream deltas
through it (agent stream delivery, gateway stream consumer, gateway final reply). The tests show:
 - a DSML tool_calls span split over 3 deltas is removed, text before and after it stays;
 - text without markup passes byte-identical, also when split in deltas;
 - ``strip_tool_call_markup`` of a final answer with only markup gives the warning reply on a chat surface;
 - an unclosed span at stream end is dropped by ``flush``, a benign marker-prefix tail is kept;
 - the gateway stream consumer removes a split span from the text it shows.
"""
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agent.tool_call_scrubber import StreamingToolCallScrubber, strip_tool_call_markup

# Hermes imports move the temp dir below HERMES_HOME; keep our own base outside of it.
_TMP_BASE = tempfile.gettempdir()


def run_stream(deltas):
    scrubber = StreamingToolCallScrubber()
    out = "".join(scrubber.feed(d) for d in deltas)
    return out + scrubber.flush()


class ScrubberTests(unittest.TestCase):
    def test_span_split_over_three_deltas_is_removed(self):
        deltas = [
            'Before <|DSML|tool_calls><|DSML|invoke name="write_file">',
            '<|DSML|parameter name="content">{"a": 1}',
            "</|DSML|parameter></|DSML|invoke><|DSML|/tool_calls> After",
        ]
        self.assertEqual(run_stream(deltas), "Before  After")

    def test_marker_split_inside_the_marker(self):
        deltas = ["Hi <|DS", "ML|tool_calls>secret</tool", "_calls> bye"]
        self.assertEqual(run_stream(deltas), "Hi  bye")

    def test_fullwidth_markers(self):
        text = "a <｜DSML｜tool_calls>x<｜DSML｜/tool_calls> b"
        self.assertEqual(run_stream(list(text)), "a  b")

    def test_text_without_markup_is_byte_identical(self):
        text = "Plain <b>text</b> with < and <| and |> chars.\n\n  Trailing  \n"
        self.assertEqual(strip_tool_call_markup(text), text)
        self.assertEqual(run_stream([text]), text)
        self.assertEqual(run_stream(list(text)), text)

    def test_unclosed_span_at_stream_end_is_dropped(self):
        scrubber = StreamingToolCallScrubber()
        out = scrubber.feed("Start <|DSML|tool_calls><|DSML|invoke name=")
        out += scrubber.feed('"x"> {"long": "args')
        out += scrubber.flush()
        self.assertEqual(out, "Start ")
        self.assertEqual(scrubber.feed("next"), "next")

    def test_benign_marker_prefix_tail_is_flushed(self):
        scrubber = StreamingToolCallScrubber()
        out = scrubber.feed("value <|DS")
        self.assertEqual(out, "value ")
        self.assertEqual(scrubber.flush(), "<|DS")

    def test_reset_clears_state(self):
        scrubber = StreamingToolCallScrubber()
        scrubber.feed("<|DSML|tool_calls>abc")
        scrubber.reset()
        self.assertEqual(scrubber.feed("clean"), "clean")


class GatewayTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="hermes-home-", dir=_TMP_BASE)
        self.addCleanup(shutil.rmtree, home, True)
        env = patch.dict(os.environ, {"HERMES_HOME": home})
        env.start()
        self.addCleanup(env.stop)

    def test_final_answer_with_only_markup_gives_warning_reply(self):
        from gateway.run import _sanitize_gateway_final_response

        text = '<|DSML|tool_calls><|DSML|invoke name="write_file"></|DSML|invoke><|DSML|/tool_calls>'
        reply = _sanitize_gateway_final_response("telegram", text)
        self.assertIn("internal tool call", reply)
        self.assertNotIn("DSML", reply)

    def test_final_answer_keeps_text_around_markup(self):
        from gateway.run import _sanitize_gateway_final_response

        text = "Done.\n<|DSML|tool_calls>x<|DSML|/tool_calls>\nBye."
        reply = _sanitize_gateway_final_response("telegram", text)
        self.assertNotIn("DSML", reply)
        self.assertTrue(reply.startswith("Done."))
        self.assertTrue(reply.endswith("Bye."))

    def test_final_answer_without_markup_is_unchanged(self):
        from gateway.run import _sanitize_gateway_final_response

        self.assertEqual(_sanitize_gateway_final_response("telegram", "  Hello there  "), "  Hello there  ")

    def test_stream_consumer_removes_split_span(self):
        from gateway.stream_consumer import GatewayStreamConsumer

        consumer = GatewayStreamConsumer(adapter=object(), chat_id="c1")
        for delta in ("Hello <|DSML|tool_c", 'alls><|DSML|invoke name="x">', "{}<|DSML|/tool_calls> world"):
            consumer._filter_and_accumulate(delta)
        consumer._flush_think_buffer()
        self.assertEqual(consumer._accumulated, "Hello  world")


if __name__ == "__main__":
    unittest.main()
