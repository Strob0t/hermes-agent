"""Wait for the writers a test started, before its temp home is removed.

Register with ``addCleanup`` after ``tmp.cleanup``: cleanups run in reverse order.
"""
import threading

from gateway.status import flush_runtime_status


def wait_for_status_writer() -> None:
    """The runtime-status file is written off the loop by ``gateway-runtime-status-writer``."""
    assert flush_runtime_status(timeout=60), "runtime-status writer did not flush in 60 s"


def wait_for_detached_children() -> None:
    """A CLI start spawns detached installers that outlive it; their reap threads end with them."""
    for thread in threading.enumerate():
        if thread.name.startswith("reap-child-"):
            thread.join(60)
            assert not thread.is_alive(), thread.name
