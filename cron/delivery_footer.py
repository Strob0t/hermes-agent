"""Footer line of a wrapped cron delivery."""

from typing import Any


def management_footer(job: dict[str, Any]) -> str:
    """How the reader manages the job; a ``pause_after_delivery`` watcher says it pauses itself."""
    if job.get("pause_after_delivery"):
        return (
            "This watcher pauses automatically after this alert. "
            f"To resume or manage it, send me a new message (job_id: {job.get('id', '')})."
        )
    return (
        "To stop or manage this job, send me a new message "
        f"(e.g. \"stop reminder {job.get('name', job.get('id', ''))}\")."
    )
