# type: ignore  # fork test: narrows Optional state and stubs attributes at runtime, as upstream tests/ (excluded from the ty gate) do
"""Tests of the gateway event-loop probe health port (source fork f3f783b6986e), run in the image build.

The patch adds ``gateway/loop_health.py``, which keeps the last liveness ``ProbeSnapshot``
(consecutive misses and response time) under a lock. The loop liveness watchdog records each probe
result there, and the gateway health export appends ``hermes.gateway.loop.responsive``,
``hermes.gateway.loop.consecutive_misses`` and ``hermes.gateway.loop.response_seconds``.
A loop liveness error text is classified as ``loop_unresponsive``. The tests show:
 - after 3 recorded probes with known lag values, the export holds the values of the last probe;
 - with no recorded probe, the export has no loop metrics and is otherwise unchanged;
 - the real watchdog records answered probes (0 misses) and counts missed probes;
 - the 2 probe messages come once and in sequence, and a blocked log handler stops neither the exit
   nor the next probes, and collects no threads;
 - a reset drops the queued lines, a writer that fails is replaced, and a forked child logs again;
 - a loop liveness error text classifies as ``loop_unresponsive``.
"""
import asyncio
import logging
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

_HOME = tempfile.mkdtemp(prefix="hermes-loop-health-")
_ENV = patch.dict(os.environ, {"HERMES_HOME": _HOME})


def setUpModule():
    global export, classify_gateway_error, loop_health, start_loop_liveness_watchdog
    _ENV.start()
    from agent.monitoring import gateway_health_export as export
    from agent.monitoring.gateway_health import classify_gateway_error
    from gateway import loop_health
    from gateway.shutdown_watchdog import start_loop_liveness_watchdog


def tearDownModule():
    _ENV.stop()


LOOP_NAMES = (
    "hermes.gateway.loop.responsive",
    "hermes.gateway.loop.consecutive_misses",
    "hermes.gateway.loop.response_seconds",
)


def exported():
    """Return the (name, value) pairs of the runtime health snapshot."""
    return [(m.name, m.value) for m in export._read_runtime_snapshot({}).metrics]


def wait_for(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return False


class EnvCase(unittest.TestCase):
    def setUp(self):
        loop_health.reset_probe()
        self.addCleanup(loop_health.reset_probe)


class ExportTest(EnvCase):
    def test_three_probes_export_the_last_values(self):
        for misses, lag in ((0, 0.125), (1, 10.5), (2, 10.25)):
            loop_health.record_probe(misses=misses, response_seconds=lag)
        values = dict(exported())
        self.assertEqual(values["hermes.gateway.loop.responsive"], 0)
        self.assertEqual(values["hermes.gateway.loop.consecutive_misses"], 2)
        self.assertEqual(values["hermes.gateway.loop.response_seconds"], 10.25)
        for name in LOOP_NAMES:
            self.assertIn(name, export._OBSERVABLE_METRIC_NAMES)

    def test_recovered_probe_exports_responsive(self):
        for misses, lag in ((1, 10.5), (2, 10.25), (0, 0.0625)):
            loop_health.record_probe(misses=misses, response_seconds=lag)
        values = dict(exported())
        self.assertEqual(values["hermes.gateway.loop.responsive"], 1)
        self.assertEqual(values["hermes.gateway.loop.consecutive_misses"], 0)
        self.assertEqual(values["hermes.gateway.loop.response_seconds"], 0.0625)

    def test_no_probe_leaves_export_unchanged(self):
        before = [name for name, _ in exported()]
        self.assertFalse(set(LOOP_NAMES) & set(before))
        loop_health.record_probe(misses=0, response_seconds=0.5)
        with_probe = [name for name, _ in exported()]
        loop_health.reset_probe()
        after = [name for name, _ in exported()]
        self.assertEqual(after, before)
        self.assertEqual([n for n in with_probe if n not in LOOP_NAMES], before)


class _DeafLoop:
    """Loop double that accepts the probe callback but never runs it (a frozen loop)."""

    def call_soon_threadsafe(self, _cb):
        return None


class WatchdogRecordTest(EnvCase):
    def test_answered_probes_record_zero_misses(self):
        loop = asyncio.new_event_loop()
        runner = threading.Thread(target=loop.run_forever, daemon=True)
        runner.start()
        self.addCleanup(loop.close)
        self.addCleanup(runner.join, 5)
        self.addCleanup(loop.call_soon_threadsafe, loop.stop)
        handle = start_loop_liveness_watchdog(loop, probe_interval=0.02, probe_timeout=1.0, max_strikes=1000)
        self.addCleanup(handle.join, 5)
        self.addCleanup(handle.stop)
        self.assertTrue(wait_for(lambda: loop_health.probe_snapshot() is not None))
        snap = loop_health.probe_snapshot()
        self.assertEqual(snap.misses, 0)
        self.assertGreaterEqual(snap.response_seconds, 0.0)
        self.assertLess(snap.response_seconds, 1.0)

    def test_missed_probes_count_up(self):
        with patch("gateway.shutdown_watchdog._hard_exit") as hard_exit:
            handle = start_loop_liveness_watchdog(
                _DeafLoop(), probe_interval=0.01, probe_timeout=0.03, max_strikes=1000)
            try:
                ok = wait_for(lambda: (loop_health.probe_snapshot() or loop_health.ProbeSnapshot(0, 0)).misses >= 2)
            finally:
                handle.stop()
                handle.join(5)
        self.assertTrue(ok)
        snap = loop_health.probe_snapshot()
        self.assertGreaterEqual(snap.misses, 2)
        self.assertGreaterEqual(snap.response_seconds, 0.03)
        hard_exit.assert_not_called()


class _ScriptedLoop:
    """Loop double that answers a probe only when the script says so; answers after the script."""

    def __init__(self, *answers):
        self._answers = list(answers)

    def call_soon_threadsafe(self, cb):
        if not self._answers or self._answers.pop(0):
            cb()


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append((record.levelname, record.getMessage()))


class _Blocked(logging.Handler):
    """Log handler that hangs until the test releases it."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release_all = threading.Event()

    def emit(self, record):
        self.entered.set()
        self.release_all.wait()


class _Abort(BaseException):
    pass


class _AbortOnce(_Capture):
    """Capture handler whose first line raises an exception that is not an ``Exception``."""

    def emit(self, record):
        if not self.lines:
            self.lines.append(None)
            raise _Abort
        super().emit(record)


def log_workers():
    return [t for t in threading.enumerate() if t.name == "gateway-loop-health-log"]


class WatchdogLogTest(EnvCase):
    def attach(self, handler):
        level = loop_health.logger.level
        loop_health.logger.setLevel(logging.INFO)
        loop_health.logger.addHandler(handler)
        self.addCleanup(loop_health.logger.setLevel, level)
        self.addCleanup(loop_health.logger.removeHandler, handler)
        return handler

    def attach_blocked(self):
        handler = self.attach(_Blocked())
        self.addCleanup(wait_for, lambda: not log_workers())
        self.addCleanup(handler.release_all.set)
        return handler

    def watch(self, loop, **kwargs):
        handle = start_loop_liveness_watchdog(loop, probe_interval=0.01, probe_timeout=0.03, **kwargs)
        self.addCleanup(handle.join, 5)
        self.addCleanup(handle.stop)
        return handle

    def test_messages_come_once_and_in_sequence(self):
        capture = self.attach(_Capture())
        self.watch(_ScriptedLoop(True, False, False, True), max_strikes=1000)
        self.assertTrue(wait_for(lambda: len(capture.lines) >= 3))
        time.sleep(0.2)  # good probes go on: they add no line and no thread
        self.assertEqual([level for level, _ in capture.lines], ["WARNING", "WARNING", "INFO"])
        for misses in (1, 2):
            self.assertRegex(capture.lines[misses - 1][1],
                             rf"^Gateway event loop liveness probe timed out: consecutive_misses={misses} "
                             r"response_seconds=\d+\.\d{3}$")
        self.assertEqual(capture.lines[2][1], "Gateway event loop liveness recovered after 2 missed probe(s)")
        self.assertEqual(log_workers(), [])

    def test_blocked_log_does_not_stop_the_exit(self):
        blocked = self.attach_blocked()
        exited = threading.Event()
        with patch("gateway.shutdown_watchdog._run_liveness_forensics", return_value=True), \
                patch("gateway.shutdown_watchdog._hard_exit", side_effect=lambda _code: exited.set()):
            handle = self.watch(_DeafLoop(), max_strikes=3)
            self.assertTrue(exited.wait(10))
            handle.stop()
            handle.join(5)
        self.assertTrue(blocked.entered.is_set())

    def test_blocked_log_keeps_one_worker_and_a_current_snapshot(self):
        blocked = self.attach_blocked()
        self.watch(_DeafLoop(), max_strikes=1000)
        self.assertTrue(wait_for(lambda: (loop_health.probe_snapshot() or
                                          loop_health.ProbeSnapshot(0, 0)).misses >= 10))
        self.assertTrue(blocked.entered.is_set())
        self.assertEqual(len(log_workers()), 1)

    def test_blocked_recovery_message_does_not_stop_the_watchdog(self):
        blocked = _Blocked()
        blocked.setLevel(logging.INFO)
        blocked.addFilter(lambda record: record.levelno == logging.INFO)
        self.attach(blocked)
        self.addCleanup(wait_for, lambda: not log_workers())
        self.addCleanup(blocked.release_all.set)
        self.watch(_ScriptedLoop(False, True, False, False, True), max_strikes=1000)
        self.assertTrue(blocked.entered.wait(5))
        self.assertTrue(wait_for(lambda: loop_health.probe_snapshot().misses == 2))
        self.assertTrue(wait_for(lambda: loop_health.probe_snapshot().misses == 0))

    def test_reset_drops_the_queued_lines(self):
        capture = self.attach(_Capture())
        loop_health.record_probe(misses=1, response_seconds=1.0)
        loop_health.record_probe(misses=2, response_seconds=2.0)
        self.assertTrue(loop_health.needs_writer())
        loop_health.reset_probe()
        self.assertFalse(loop_health.needs_writer())
        loop_health.write_log()
        self.assertEqual(capture.lines, [])

    def test_failed_writer_is_replaced(self):
        capture = self.attach(_AbortOnce())
        for misses in (1, 2):
            loop_health.record_probe(misses=misses, response_seconds=1.0)
        with self.assertRaises(_Abort):
            loop_health.write_log()
        self.assertTrue(loop_health.needs_writer())
        loop_health.write_log()
        self.assertEqual([level for level, _ in capture.lines[1:]], ["WARNING"])
        self.assertFalse(loop_health.needs_writer())

    @unittest.skipUnless(hasattr(os, "fork"), "needs os.fork")
    def test_forked_child_gets_its_own_writer(self):
        capture = self.attach(_Blocked())
        loop_health.record_probe(misses=1, response_seconds=1.0)
        writer = threading.Thread(target=loop_health.write_log, daemon=True)
        writer.start()
        self.addCleanup(writer.join, 5)
        self.addCleanup(capture.release_all.set)
        self.assertTrue(capture.entered.wait(5))
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                loop_health.logger.handlers.clear()
                child = _Capture()
                loop_health.logger.addHandler(child)
                loop_health.record_probe(misses=2, response_seconds=1.0)
                if loop_health.needs_writer():
                    loop_health.write_log()
                code = 0 if [level for level, _ in child.lines] == ["WARNING"] else 2
            finally:
                os._exit(code)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)


class ClassifyTest(unittest.TestCase):
    def test_liveness_text_is_loop_unresponsive(self):
        text = "Gateway event loop missed 3 consecutive liveness probes"
        self.assertEqual(classify_gateway_error(text), "loop_unresponsive")
        self.assertEqual(classify_gateway_error("request timed out"), "timeout")


if __name__ == "__main__":
    unittest.main()
