"""Tests of the opt-in stream data-URL export port (fork finding 1c607768b245) in the API server.

With ``gateway.api_server.stream_data_url_exports: true``, the SSE chat-completions stream rewrites
each inline ``data:...`` URL in the reply text to a ``/v1/files/<id>.<ext>`` URL (the bytes go to the
media cache and the file-export registry) and the route ``GET /v1/files/<id>[.<ext>]`` serves them
with the same bearer auth as the other routes. The goal flags ``no_park`` and ``dont_ask_user_input``
select a no-ask continuation prompt. The tests show:
 - with the default config, a stream with a data URL is unchanged and /v1/files is not routed;
 - when enabled, a data URL split over many chunks is replaced by a /v1/files URL, GET returns the
   exact bytes with the key and 401 without it, and a wrong extension gives 404;
 - the filter keeps plain text, a broken data URL and a text cut at "data:" as they are;
 - a goal without the flags gives the base continuation prompt; with ``dont_ask_user_input`` the
   no-ask variant (also with contract and subgoals); the flags survive a state JSON round trip, and
   ``no_park`` turns a judge ``wait`` verdict into ``continue``.
aiohttp is an optional extra, so the tests use a small stand-in for ``web`` and a fake SSE response.
Each test uses its own temporary HERMES_HOME.
"""
import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gateway.platforms import api_server
from gateway.platforms.api_server import APIServerAdapter, _StreamDataURLFilter
from hermes_cli.goals import manager as goals
from hermes_cli.goals import (
    CONTINUATION_PROMPT_TEMPLATE,
    CONTINUATION_PROMPT_WITH_CONTRACT_TEMPLATE,
    CONTINUATION_PROMPT_WITH_SUBGOALS_TEMPLATE,
    GoalContract,
    GoalManager,
    GoalState,
    _build_continuation_prompt,
)

KEY = "test-key"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(range(64))
import base64

DATA_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()
TEXT = f"Here: ![icon]({DATA_URL}) done."


class _FileResponse:
    def __init__(self, path):
        self.path = Path(path)
        self.status = 200


class _JsonResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status


class _StandinWeb:
    """The ``web`` surface the handlers use (aiohttp is not installed in the image build)."""

    FileResponse = _FileResponse

    @staticmethod
    def json_response(payload, status=200, headers=None):
        return _JsonResponse(payload, status)


class FakeSSE:
    def __init__(self):
        self.frames = []

    async def write(self, data):
        self.frames.append(data)

    def content(self):
        """The concatenated ``delta.content`` text of all chunk frames."""
        out = []
        for frame in self.frames:
            if not frame.startswith(b"data: {"):
                continue
            for choice in json.loads(frame[6:]).get("choices", []):
                out.append(choice["delta"].get("content") or "")
        return "".join(out)


def request(headers=None, match_info=None):
    return SimpleNamespace(
        host="localhost:8642", scheme="http", headers=headers or {}, match_info=match_info or {},
        remote="127.0.0.1", path="/v1/files/x", path_qs="/v1/files/x", method="GET")


class _ApiCase(unittest.IsolatedAsyncioTestCase):
    config_text = ""

    async def asyncSetUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        env = patch.dict(os.environ, {"HERMES_HOME": self.home, "TERMINAL_ENV": "local"})
        env.start()
        self.addCleanup(env.stop)
        web = patch.object(api_server, "web", _StandinWeb)
        web.start()
        self.addCleanup(web.stop)
        if self.config_text:
            await asyncio.to_thread(Path(self.home, "config.yaml").write_text, self.config_text, encoding="utf-8")
        from gateway.config import PlatformConfig
        self.api = APIServerAdapter(PlatformConfig(enabled=True, extra={"key": KEY}))
        self.sse = FakeSSE()

        async def prepare(request, session_id, gateway_session_key):
            return self.sse
        self.api._prepare_sse_response = prepare

    async def stream(self, chunks):
        """Run the SSE chat writer over ``chunks`` of reply text; return the written content."""
        q = asyncio.Queue()
        for chunk in chunks:
            q.put_nowait(chunk)
        q.put_nowait(None)

        async def agent():
            return {"final_response": "".join(chunks)}, {}
        task = asyncio.ensure_future(agent())
        await self.api._write_sse_chat_completion(
            request(), "chatcmpl-1", "m", 1, q, task)
        return self.sse.content()

    def route_paths(self):
        return [row[1] for row in self.api._http_route_table()]


class DefaultConfigTest(_ApiCase):
    async def test_default_stream_is_unchanged(self):
        chunks = [TEXT[i:i + 7] for i in range(0, len(TEXT), 7)]
        self.assertEqual(await self.stream(chunks), TEXT)

    async def test_default_does_not_route_files(self):
        self.assertFalse([p for p in self.route_paths() if p.startswith("/v1/files")])


class EnabledTest(_ApiCase):
    config_text = "gateway:\n  api_server:\n    stream_data_url_exports: true\n"

    def cached_files(self):
        return sorted(p for p in Path(self.home).rglob("*") if p.is_file() and p.suffix == ".png")

    async def test_split_data_url_becomes_files_url(self):
        chunks = [TEXT[i:i + 5] for i in range(0, len(TEXT), 5)]
        out = await self.stream(chunks)
        self.assertNotIn("data:", out)
        self.assertTrue(out.startswith("Here: ![icon](http://localhost:8642/v1/files/"), out)
        self.assertTrue(out.endswith(".png) done."), out)
        self.assertEqual(len(self.cached_files()), 1)

    async def test_route_is_registered(self):
        self.assertTrue([p for p in self.route_paths() if p.startswith("/v1/files")])

    async def test_get_returns_bytes_with_key_and_401_without(self):
        out = await self.stream([TEXT])
        name = out.split("/v1/files/")[1].split(")")[0]
        file_id, ext = name.split(".")
        auth = {"Authorization": f"Bearer {KEY}"}
        ok = await self.api._handle_get_file(request(auth, {"file_id": file_id, "ext": "." + ext}))
        self.assertEqual(ok.status, 200)
        self.assertEqual(ok.path.read_bytes(), PNG)
        no_key = await self.api._handle_get_file(request({}, {"file_id": file_id, "ext": "." + ext}))
        self.assertEqual(no_key.status, 401)
        bad_key = await self.api._handle_get_file(
            request({"Authorization": "Bearer wrong"}, {"file_id": file_id, "ext": "." + ext}))
        self.assertEqual(bad_key.status, 401)

    async def test_wrong_extension_and_unknown_id_give_404(self):
        out = await self.stream([TEXT])
        file_id = out.split("/v1/files/")[1].split(".")[0]
        auth = {"Authorization": f"Bearer {KEY}"}
        wrong = await self.api._handle_get_file(request(auth, {"file_id": file_id, "ext": ".jpg"}))
        self.assertEqual(wrong.status, 404)
        unknown = await self.api._handle_get_file(request(auth, {"file_id": "0" * 32, "ext": ""}))
        self.assertEqual(unknown.status, 404)

    async def test_forced_host_and_port_change_the_url(self):
        env = {"API_SERVER_FILE_RESPONSE_FORCE_HOST": "files.example.test",
               "API_SERVER_FILE_RESPONSE_FORCE_PORT": "9443"}
        with patch.dict(os.environ, env):
            out = await self.stream([TEXT])
        self.assertIn("http://files.example.test:9443/v1/files/", out)


class FilterTest(_ApiCase):
    config_text = "gateway:\n  api_server:\n    stream_data_url_exports: true\n"

    def run_filter(self, chunks):
        flt = _StreamDataURLFilter(self.api, request())
        return "".join(flt.feed(c) for c in chunks) + flt.flush(), flt

    async def test_plain_text_passes_through(self):
        out, flt = self.run_filter(["Hello ", "wor", "ld, da", "ta: none"])
        self.assertEqual(out, "Hello world, data: none")
        self.assertEqual(flt.inline_blocks, [])

    async def test_broken_data_url_is_kept(self):
        text = "x data:image/png;base64,@@@@ y"
        out, _ = self.run_filter([text[:12], text[12:]])
        self.assertEqual(out, text)

    async def test_trailing_prefix_is_flushed_at_the_end(self):
        out, _ = self.run_filter(["end da"])
        self.assertEqual(out, "end da")

    async def test_block_describes_the_export(self):
        _, flt = self.run_filter([TEXT])
        self.assertEqual(len(flt.inline_blocks), 1)
        block = flt.inline_blocks[0]
        self.assertEqual((block["type"], block["mime_type"]), ("output_image", "image/png"))


class GoalFlagsTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def manager(self, **flags):
        mgr = GoalManager("session-1")
        mgr.set("ship it", **flags)
        return mgr

    def test_flags_default_false_and_prompt_is_base(self):
        mgr = self.manager()
        self.assertFalse(mgr.state.no_park)
        self.assertFalse(mgr.state.dont_ask_user_input)
        self.assertEqual(mgr.next_continuation_prompt(), CONTINUATION_PROMPT_TEMPLATE.format(goal="ship it"))

    def test_no_ask_prompt_does_not_tell_to_ask_the_user(self):
        mgr = self.manager(dont_ask_user_input=True)
        prompt = mgr.next_continuation_prompt()
        self.assertNotEqual(prompt, CONTINUATION_PROMPT_TEMPLATE.format(goal="ship it"))
        self.assertNotIn("input from the user", prompt)
        self.assertIn("keep going", prompt)

    def test_no_park_alone_keeps_the_base_prompt(self):
        mgr = self.manager(no_park=True)
        self.assertEqual(mgr.next_continuation_prompt(), CONTINUATION_PROMPT_TEMPLATE.format(goal="ship it"))

    def test_builder_variants(self):
        self.assertEqual(_build_continuation_prompt("g"), CONTINUATION_PROMPT_TEMPLATE.format(goal="g"))
        self.assertEqual(
            _build_continuation_prompt("g", contract_block="C"),
            CONTINUATION_PROMPT_WITH_CONTRACT_TEMPLATE.format(goal="g", contract_block="C"))
        self.assertEqual(
            _build_continuation_prompt("g", subgoals_block="S"),
            CONTINUATION_PROMPT_WITH_SUBGOALS_TEMPLATE.format(goal="g", subgoals_block="S"))
        for kwargs, marker in (({}, "Goal: g"), ({"contract_block": "C"}, "C\n\n"),
                               ({"subgoals_block": "S"}, "S\n\n")):
            prompt = _build_continuation_prompt("g", dont_ask_user_input=True, **kwargs)
            self.assertIn(marker, prompt)
            self.assertNotIn("input from the user", prompt)
            self.assertIn("keep going", prompt)

    def test_flags_survive_json_round_trip_and_old_rows_load_false(self):
        state = GoalState(goal="g", no_park=True, dont_ask_user_input=True)
        back = GoalState.from_json(state.to_json())
        self.assertTrue(back.no_park and back.dont_ask_user_input)
        old = json.loads(GoalState(goal="g").to_json())
        old.pop("no_park")
        old.pop("dont_ask_user_input")
        loaded = GoalState.from_json(json.dumps(old))
        self.assertFalse(loaded.no_park or loaded.dont_ask_user_input)

    def judge(self, mgr, verdict):
        reply = (verdict, "r", False, {"seconds": 60} if verdict == "wait" else None, False)
        with patch.object(goals, "judge_goal", return_value=reply):
            return mgr.evaluate_after_turn("did a step")

    def test_no_park_turns_wait_into_continue(self):
        self.assertTrue(self.judge(self.manager(no_park=True), "wait")["should_continue"])
        self.assertFalse(self.judge(self.manager(), "wait")["should_continue"])

    def test_contract_type_is_still_used(self):
        mgr = self.manager(dont_ask_user_input=True)
        mgr.set_contract(GoalContract(outcome="o", verification="v"))
        self.assertIn("Completion contract", mgr.next_continuation_prompt())


if __name__ == "__main__":
    unittest.main()
