# type: ignore  # fork test: stubs run_job (the real one starts an LLM agent)
"""cron.failure_pause_threshold: a recurring job auto-pauses when its failure_streak reaches it.

Through ``run_one_job`` with a failing ``run_job`` stub:
 - default (0): the job stays scheduled after 3 failures;
 - threshold 2: the 2nd failure pauses the job, clears next_run_at, and the notice says so;
 - threshold 2 and a one-shot job: no pause;
 - resume_job restarts a paused job with a reset streak.
"""
import os
import tempfile
import unittest
from unittest.mock import patch

_HOME = tempfile.mkdtemp(prefix="hermes-failure-pause-")
os.environ["HERMES_HOME"] = _HOME

from cron import jobs, scheduler


class FailurePauseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=_HOME)
        store = jobs.use_cron_store(self._tmp.name)
        store.__enter__()
        self.addCleanup(store.__exit__, None, None, None)
        self.addCleanup(self._tmp.cleanup)

    def _fail(self, job_id, threshold, notices):
        cfg = {"cron": {"failure_pause_threshold": threshold}}
        stored = next(j for j in jobs.load_jobs() if j["id"] == job_id)
        with patch("cron.scheduler.load_config", return_value=cfg), \
                patch("cron.jobs._cron_config_number", side_effect=lambda k, d, c: c(cfg["cron"].get(k, d))), \
                patch.object(scheduler, "run_job", return_value=(False, "out", "", "boom")), \
                patch("cron.delivery_queue.enqueue",
                      side_effect=lambda eid, job, content, **kw: notices.append(content) or {"status": "pending"}):
            scheduler.run_one_job(dict(stored))
        return next(j for j in jobs.load_jobs() if j["id"] == job_id)

    def test_default_off_never_pauses(self):
        job = jobs.create_job(prompt="p", schedule="every 1h", deliver="telegram")
        for _ in range(3):
            stored = self._fail(job["id"], 0, [])
        self.assertEqual(stored["state"], "scheduled")
        self.assertTrue(stored["enabled"])

    def test_threshold_pauses_with_notice_and_resume_resets(self):
        job = jobs.create_job(prompt="p", schedule="every 1h", deliver="telegram")
        notices = []
        first = self._fail(job["id"], 2, notices)
        self.assertEqual(first["state"], "scheduled")
        second = self._fail(job["id"], 2, notices)
        self.assertEqual(second["state"], "paused")
        self.assertFalse(second["enabled"])
        self.assertIsNone(second["next_run_at"])
        self.assertIn("Auto-paused", second["paused_reason"])
        self.assertIn("is now paused", notices[-1])
        resumed = jobs.resume_job(job["id"])
        self.assertEqual(resumed["state"], "scheduled")
        self.assertEqual(resumed["failure_streak"], 0)

    def test_oneshot_is_not_paused(self):
        job = jobs.create_job(prompt="p", schedule="in 5m", deliver="telegram")
        stored = self._fail(job["id"], 1, [])
        self.assertNotEqual(stored.get("state"), "paused")


if __name__ == "__main__":
    unittest.main()
