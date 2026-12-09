# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the MCP progress-timeout port (tools/mcp_tool_loop.py, tools/mcp_tool_handlers.py).

The patch makes the MCP tool timeout an idle timeout: each ``notifications/progress`` from the
server refreshes the deadline, and the total call time stays capped at 4x the configured timeout.
The handler always sends a progress callback (so a ``progressToken``), also with no UI progress sink.
The tests run a real stdio MCP server with ``timeout: 0.4`` in a temp HERMES_HOME and show:
 - a call with no progress times out at about 1x the timeout;
 - a call that reports progress every 0.25x finishes after 2x the timeout; no progress sink is
   bound, and the SDK server sends progress only for a request with a progressToken, so this
   also shows that the token is sent;
 - a call that reports progress all the time is cut at about 4x the timeout.
"""
import json
import os
import re
import sys
import tempfile
import textwrap
import time
import unittest

# tools/mcp_tool_loop.py:_run_on_mcp_loop raises
# "MCP call timed out after <x>s (idle timeout: ..., absolute cap: ...)". <x> is measured inside the
# timeout window under test, so it is the only time an assertion about a timeout bound may use. Wall
# time around the window (lazy imports, dispatch overhead, scheduling delay of a loaded host) is
# real but belongs to no bound here; wall clock is kept as a hang guard only.
_REPORTED = re.compile(r"timed out after ([0-9.]+)s")

# One scale factor for every duration below (idle timeout, tick gaps, sleeps, margins). The
# relations stay 1x / 2x / 4x; only the time budget grows. At SCALE=1 the per-tick slack is 0.2s and
# the 4x margin 0.6s, both below the scheduling delay of a loaded host. Scaling every duration
# together keeps the margins proportional and leaves the file well under 90s alone.
# SCALE=4 gave 1.2s of slack per tick interval and was still too small: under memory and I/O
# pressure (swap in use, PSI io full avg60 36%) the stdio server or client stalled for more than
# 1.6s, so the steady call was cut at the idle timeout. SCALE=10 gives a 3.0s slack per interval.
SCALE = 10.0
TIMEOUT = 0.4 * SCALE
# steady: a tick each 0.25x timeout, so every interval the deadline has to survive is a quarter of
# the idle window, not half of it. A tick gap of 0.5x left only 0.5x timeout of slack per interval,
# and the LAST interval also has to cover the tool's return trip: the result is handed over by the
# 0.1s poll of tools/mcp_tool_loop.py:_run_on_mcp_loop, measured 0.046-0.107s after the server's
# last report_progress over 40 runs. One descheduled interval therefore killed the call at the idle
# timeout. With 8 ticks the total is still 2x timeout, so passing the 1x mark continues to depend
# on the progress refresh, while no single interval needs a small slack.
_TICK_GAP = 0.25 * TIMEOUT
_TICKS = 8                      # 8 x 0.25x = 2x timeout total
_ENDLESS_GAP = 0.25 * TIMEOUT   # endless: ticks all the time -> runs into the 4x absolute cap
_SILENT_SLEEP = 3 * TIMEOUT     # silent: no progress at all -> dies at the 1x idle timeout

# Connect budget for the 3 test servers in setUpClass only (config key per server, so no
# production default changes). The default 60s is bounded by the discovery pass budget of
# min(120 * waves, 300)s (tools/mcp_tool_discovery.py:495); with 3 servers under the default
# concurrency cap of 4 that is ONE wave of 120s, which a loaded host can exhaust. 100s keeps every
# connect inside that single wave while giving each one far more room than a local spawn needs.
_CONNECT_TIMEOUT = 100.0
_DISCOVERY_ATTEMPTS = 2         # one retry: a cancelled first pass leaves nothing registered

SERVER = textwrap.dedent(f'''\
    import anyio
    from mcp.server.mcpserver import MCPServer, Context
    app = MCPServer("prog")

    async def _ticks(ctx, n, gap):
        for i in range(n):
            await anyio.sleep(gap)
            await ctx.report_progress(i + 1, n, f"tick {{i + 1}}")

    @app.tool()
    async def warm(ctx: Context) -> str:
        return "warm-done"

    @app.tool()
    async def silent(ctx: Context) -> str:
        await anyio.sleep({_SILENT_SLEEP!r})
        return "silent-done"

    @app.tool()
    async def steady(ctx: Context) -> str:
        await _ticks(ctx, {_TICKS!r}, {_TICK_GAP!r})
        return "steady-done"

    @app.tool()
    async def endless(ctx: Context) -> str:
        await _ticks(ctx, 40, {_ENDLESS_GAP!r})
        return "endless-done"

    app.run()
''')


class McpProgressTimeoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        home = cls._tmp.name
        server = os.path.join(home, "server.py")
        with open(server, "w", encoding="utf-8") as f:
            f.write(SERVER)
        names = ("silent", "steady", "endless")
        # connect_timeout per server (default 60s, tools/mcp_tool.py:319). The connect only has to
        # spawn a local python and finish the MCP handshake, but a loaded host deschedules both;
        # a connect that overruns is cancelled and the server is dropped from this pass.
        cfg = "mcp_servers:\n" + "".join(
            f"  p{n}:\n    command: {json.dumps(sys.executable)}\n    args: [{json.dumps(server)}]\n"
            f"    timeout: {TIMEOUT}\n    connect_timeout: {_CONNECT_TIMEOUT}\n" for n in names)
        with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as f:
            f.write(cfg)
        cls._old_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = home
        # Bundled backend plugins auto-load eagerly (hermes_cli/plugins_discovery.py:313), 32 of
        # them in-tree, each bounded by plugins.load_timeout_seconds (10s default,
        # hermes_cli/plugins_loader.py:44). Under load two of them hit that deadline and burned 20s
        # of this setUpClass before the MCP connects even started, which is what pushed the
        # discovery pass over its own budget. This test needs no plugin: point the bundled dir at an
        # empty directory for this process only, so discovery finds no manifest to load.
        cls._old_bundled = os.environ.get("HERMES_BUNDLED_PLUGINS")
        cls._empty_plugins = tempfile.TemporaryDirectory()
        os.environ["HERMES_BUNDLED_PLUGINS"] = cls._empty_plugins.name

        from tools.mcp import manager as disc
        from tools.registry import registry
        cls.registry = registry
        # An earlier MCP test in the same process can leave a connect-retry cooldown behind (30s
        # geometric backoff, stamped by _record_connect_failure for a connect that failed or was
        # too slow). _select_new_servers drops every name still in backoff, so discovery spawns
        # nothing and returns [] -- the bare "AssertionError: []" below. The cooldown survives in
        # the module-level ledgers of tools.mcp.client, which no HERMES_HOME switch resets, so clear
        # it for our own server names before discovering.
        from tools.mcp import runtime as mcp_core
        from tools.mcp.models import _server_key

        def _clear_connect_cooldown():
            with mcp_core._store.lock:
                for n in names:
                    key = _server_key(f"p{n}")
                    mcp_core._store.connect_retry_after.pop(key, None)
                    mcp_core._store.connect_failures.pop(key, None)

        def _all_registered(found):
            return all(f"mcp__p{n}__{n}" in found and f"mcp__p{n}__warm" in found for n in names)

        # One retry: under heavy load a connect can be cancelled mid-handshake, which registers
        # nothing and stamps the same backoff cleared above, so the first pass returns [] and every
        # test of the class errors in setUpClass. The retry clears that fresh cooldown and connects
        # again -- discovery is idempotent and only retries servers missing from the previous call.
        found = []
        for attempt in range(_DISCOVERY_ATTEMPTS):
            _clear_connect_cooldown()
            found = disc.discover_mcp_tools()
            if _all_registered(found):
                break
            if attempt + 1 < _DISCOVERY_ATTEMPTS:
                print(f"MCP discovery attempt {attempt + 1} registered {found}; retrying",
                      file=sys.stderr)
        for n in names:
            assert f"mcp__p{n}__{n}" in found, found
            assert f"mcp__p{n}__warm" in found, found
        # The first dispatch imports the approval gate lazily inside the handler
        # (tools/mcp_tool_handlers.py: "from tools.approval import ..."), which pulls in
        # approval.detection.patterns and the tools package: measured 0.3s idle and 2.6s under foreign
        # load, all of it BEFORE the call enters _run_on_mcp_loop. Import it here so that no test
        # pays it and the wall-clock hang guards stay meaningful.
        import tools.approval
        # The SDK validates the first tool result that has an output schema with
        # validate_tool_result, which imports jsonschema lazily ON the MCP event loop: measured
        # 1.5s idle and more than 4s under foreign load, inside the idle window of the guards.
        import jsonschema
        jsonschema.validate({}, {"type": "object"})
        # Whack-a-mole over single lazy imports cannot cover the whole path: the FIRST tool result
        # of a process pays one-time costs on the MCP event loop (lazy imports, building the output
        # schema validator), measured 1.5s idle and more than 4s under foreign load -- inside the
        # idle window of the timed calls. So each server answers one real `warm` call here, through
        # the same registry dispatch and the same output-schema shape as its timed tool; after that
        # every timed call is the second result of its server and starts warm. `warm` is not part of
        # any test and is never counted by one.
        for n in names:
            warm = cls.registry.dispatch(f"mcp__p{n}__warm", {})
            assert "warm-done" in warm, (n, warm)
            assert '"error"' not in warm, (n, warm)

    @classmethod
    def tearDownClass(cls):
        from tools.mcp import runtime as _loop
        from tools.mcp.runtime import shutdown_mcp_servers
        shutdown_mcp_servers()
        _loop._stop_mcp_loop()
        if cls._old_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = cls._old_home
        if cls._old_bundled is None:
            os.environ.pop("HERMES_BUNDLED_PLUGINS", None)
        else:
            os.environ["HERMES_BUNDLED_PLUGINS"] = cls._old_bundled
        cls._empty_plugins.cleanup()
        cls._tmp.cleanup()

    def call(self, name):
        start = time.monotonic()
        result = self.registry.dispatch(f"mcp__p{name}__{name}", {})
        return result, time.monotonic() - start

    def reported(self, result):
        """The seconds the MCP loop itself measured for the timed-out call."""
        match = _REPORTED.search(result)
        self.assertIsNotNone(match, f"no reported timeout in result: {result!r}")
        return float(match.group(1))

    def test_no_progress_times_out_at_1x(self):
        result, elapsed = self.call("silent")
        self.assertNotIn("silent-done", result)
        self.assertIn("timed out", result)
        self.assertLess(self.reported(result), 2 * TIMEOUT)
        self.assertLess(elapsed, 2 * TIMEOUT + 30)   # hang guard only

    def test_progress_every_quarter_timeout_finishes_after_2x(self):
        # Past 2x the idle timeout only because each tick refreshed the deadline. The result carries
        # no time of its own, so this stays on wall clock: it is a LOWER bound, and wall time can
        # only be longer than the time inside the window, so the bound stays valid under load.
        result, elapsed = self.call("steady")
        self.assertIn("steady-done", result)
        self.assertGreaterEqual(elapsed, 2 * TIMEOUT)

    def test_continuous_progress_is_cut_at_4x(self):
        result, elapsed = self.call("endless")
        self.assertNotIn("endless-done", result)
        self.assertIn("timed out", result)
        cut = self.reported(result)
        self.assertGreaterEqual(cut, 4 * TIMEOUT - 0.1 * SCALE)
        self.assertLess(cut, 4 * TIMEOUT + 0.6 * SCALE)
        self.assertLess(elapsed, 4 * TIMEOUT + 30)   # hang guard only


if __name__ == "__main__":
    unittest.main()
