# type: ignore  # fork test: stubs _deliver_result (the real one sends to a platform)
"""cron.event_log: tick events in logs/cron-events.jsonl and one alert per stale one-shot.

Through the scheduler tick (``cron.scheduler_tick.tick``):
 - default (off): no log file and no alert;
 - on: tick_start and tick_end are written, one JSON object per line;
 - on: a one-shot past its grace window is logged as stale_oneshot_detected and alerted once
   across two ticks.
"""
import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

_HOME = tempfile.mkdtemp(prefix="hermes-event-log-")
os.environ["HERMES_HOME"] = _HOME

from cron import event_log, jobs, scheduler
from cron.scheduler_tick import tick


class EventLogTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=_HOME)
        self.home = Path(self._tmp.name)
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        store = jobs.use_cron_store(self.home)
        store.__enter__()
        self.addCleanup(store.__exit__, None, None, None)
        self.addCleanup(self._tmp.cleanup)
        event_log._STALE_ALERTED.clear()
        self.alerts = []

    def _tick(self, enabled):
        cfg = {"cron": {"event_log": enabled}}
        with patch("cron.jobs._cron_config_number", side_effect=lambda k, d, c: c(cfg["cron"].get(k, d))), \
                patch.object(scheduler, "_deliver_result",
                             side_effect=lambda job, text, **kw: self.alerts.append(text)):
            return tick(verbose=False)

    def _events(self):
        path = self.home / "logs" / "cron-events.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_default_off_writes_nothing(self):
        self._tick(False)
        self.assertEqual(self._events(), [])

    def test_on_logs_tick_start_and_end(self):
        self._tick(True)
        self.assertEqual([e["event"] for e in self._events()], ["tick_start", "tick_end"])

    def test_stale_oneshot_is_logged_and_alerted_once(self):
        job = jobs.create_job(prompt="p", schedule="in 30m", deliver="telegram")
        stored = jobs.load_jobs()
        past = (jobs._hermes_now() - timedelta(hours=2)).isoformat()
        for j in stored:
            if j["id"] == job["id"]:
                j["next_run_at"] = past
        jobs.save_jobs(stored)
        self._tick(True)
        self._tick(True)
        stale = [e for e in self._events() if e["event"] == "stale_oneshot_detected"]
        self.assertEqual([e["job_id"] for e in stale], [job["id"]])
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("missed its time", self.alerts[0])


if __name__ == "__main__":
    unittest.main()
