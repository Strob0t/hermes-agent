# type: ignore  # fork test: stubs run_job (the real one starts an LLM agent)
"""Job field pause_after_delivery: pause after the first successful non-silent external delivery.

Through the cronjob tool and ``run_one_job`` (``run_job`` stubbed):
 - the field is stored on create (default absent/false) and changes on update;
 - a delivered run pauses a recurring job;
 - a [SILENT] run, a failed run and a local-deliver job stay scheduled;
 - without the field a delivered run does not pause.
"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

_HOME = tempfile.mkdtemp(prefix="hermes-pause-after-delivery-")
os.environ["HERMES_HOME"] = _HOME

from cron import jobs, scheduler
from tools.cronjob_tools import cronjob


class PauseAfterDeliveryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=_HOME)
        store = jobs.use_cron_store(self._tmp.name)
        store.__enter__()
        self.addCleanup(store.__exit__, None, None, None)
        self.addCleanup(self._tmp.cleanup)

    def _create(self, deliver="telegram", **kw):
        out = json.loads(cronjob(action="create", prompt="p", schedule="every 1h", deliver=deliver, **kw))
        self.assertTrue(out["success"], out)
        return out["job_id"]

    def _run(self, job_id, *, success=True, final="found it"):
        stored = next(j for j in jobs.load_jobs() if j["id"] == job_id)
        sent = []
        with patch.object(scheduler, "run_job", return_value=(success, "out", final, None if success else "boom")), \
                patch("cron.delivery_queue.enqueue",
                      side_effect=lambda eid, job, content, **kw: sent.append(content) or {"status": "pending"}):
            scheduler.run_one_job(dict(stored))
        return next(j for j in jobs.load_jobs() if j["id"] == job_id), sent

    def test_create_and_update_store_field(self):
        job_id = self._create(pause_after_delivery=True)
        self.assertTrue(jobs.get_job(job_id)["pause_after_delivery"])
        json.loads(cronjob(action="update", job_id=job_id, pause_after_delivery=False))
        self.assertFalse(jobs.get_job(job_id)["pause_after_delivery"])
        self.assertNotIn("pause_after_delivery", jobs.get_job(self._create()))

    def test_delivered_run_pauses_job(self):
        job_id = self._create(pause_after_delivery=True)
        job, _sent = self._run(job_id)
        self.assertEqual(job["state"], "paused")
        self.assertFalse(job["enabled"])
        self.assertIn("first non-silent delivery", job["paused_reason"])

    def test_silent_failed_and_local_runs_keep_running(self):
        silent_id = self._create(pause_after_delivery=True)
        self.assertEqual(self._run(silent_id, final="[SILENT]")[0]["state"], "scheduled")
        failed_id = self._create(pause_after_delivery=True)
        self.assertEqual(self._run(failed_id, success=False)[0]["state"], "scheduled")
        local_id = self._create(deliver="local", pause_after_delivery=True)
        self.assertEqual(self._run(local_id)[0]["state"], "scheduled")

    def test_without_field_job_keeps_running(self):
        job_id = self._create()
        self.assertEqual(self._run(job_id)[0]["state"], "scheduled")


if __name__ == "__main__":
    unittest.main()
