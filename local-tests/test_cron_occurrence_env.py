# type: ignore  # fork test: reads the saved run output of a real script run
"""Cron scripts see HERMES_CRON_JOB_ID and HERMES_CRON_OCCURRENCE_AT.

Through ``run_one_job`` with a no-agent job whose script prints both variables:
 - HERMES_CRON_JOB_ID is the job id;
 - HERMES_CRON_OCCURRENCE_AT is the ``next_run_at`` the job was dispatched with.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_HOME = tempfile.mkdtemp(prefix="hermes-occurrence-env-")
os.environ["HERMES_HOME"] = _HOME

from cron import jobs, scheduler


class OccurrenceEnvTest(unittest.TestCase):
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
        scripts = self.home / "scripts"
        scripts.mkdir()
        (scripts / "show_env.py").write_text(
            "import os\n"
            "print('ID=' + os.environ.get('HERMES_CRON_JOB_ID', ''))\n"
            "print('AT=' + os.environ.get('HERMES_CRON_OCCURRENCE_AT', ''))\n",
            encoding="utf-8")

    def test_script_gets_job_id_and_dispatched_occurrence(self):
        job = jobs.create_job(prompt="", schedule="every 1h", script="show_env.py", no_agent=True,
                              deliver="local")
        stored = next(j for j in jobs.load_jobs() if j["id"] == job["id"])
        scheduler.run_one_job(dict(stored))
        outputs = list((self.home / "cron" / "output" / job["id"]).glob("*.md"))
        self.assertEqual(len(outputs), 1)
        text = outputs[0].read_text(encoding="utf-8")
        self.assertIn(f"ID={job['id']}", text)
        self.assertIn(f"AT={stored['next_run_at']}", text)


if __name__ == "__main__":
    unittest.main()
