# type: ignore  # fork test
"""Retention sweep guard: an invalid cron.completed_retention_days must not break get_due_jobs."""
import logging
from datetime import UTC, datetime, timedelta

import pytest

from cron import jobs


def _seed(monkeypatch):
    now = datetime(2026, 1, 31, 12, tzinfo=UTC)
    monkeypatch.setattr(jobs, "_hermes_now", lambda: now - timedelta(days=30))
    completed = jobs.create_job(prompt="Once", schedule="in 1m")
    assert jobs.mark_job_run(completed["id"], success=True)
    completed = jobs.get_job(completed["id"])
    monkeypatch.setattr(jobs, "_hermes_now", lambda: now)
    recurring = jobs.create_job(prompt="Recurring", schedule="every 1h")
    assert jobs.trigger_job(recurring["id"]) is not None
    return completed, recurring["id"]


@pytest.mark.parametrize("retention", [".nan", ".inf", "1.0e300", "4000000"])
def test_invalid_retention_keeps_completed_jobs(tmp_path, monkeypatch, caplog, retention):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(f"cron:\n  completed_retention_days: {retention}\n", encoding="utf-8")
    with jobs.use_cron_store(tmp_path):
        completed, recurring_id = _seed(monkeypatch)
        assert [j["id"] for j in jobs.get_due_jobs()] == [recurring_id]
        assert jobs.get_job(completed["id"]) == completed
    assert any(r.levelno >= logging.WARNING and "completed_retention_days" in r.message for r in caplog.records)


@pytest.mark.parametrize("retention,pruned", [(7, True), (0, False), (-1, False)])
def test_valid_retention_unchanged(tmp_path, monkeypatch, retention, pruned):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(f"cron:\n  completed_retention_days: {retention}\n", encoding="utf-8")
    with jobs.use_cron_store(tmp_path):
        completed, recurring_id = _seed(monkeypatch)
        assert [j["id"] for j in jobs.get_due_jobs()] == [recurring_id]
        assert (jobs.get_job(completed["id"]) is None) == pruned
