"""Process-wide, content-free observations from the existing loop watchdog."""
from __future__ import annotations

import contextlib
import logging
import os
import threading
from collections import deque
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProbeSnapshot:
    misses: int
    response_seconds: float


_lock = threading.Lock()
_latest: ProbeSnapshot | None = None
# Bounded: behind a writer that hangs, the oldest lines are dropped.
_pending: deque[tuple[int, str, tuple[float, ...]]] = deque(maxlen=64)
# (pid, token) of the running writer: a forked child has no writer thread, so a mark of a
# different pid does not count.
_writer: tuple[int, object] | None = None


def reset_probe() -> None:
    global _latest
    with _lock:
        _latest = None
        _pending.clear()


def _writer_runs() -> bool:
    return _writer is not None and _writer[0] == os.getpid()


def probe_snapshot() -> ProbeSnapshot | None:
    with _lock:
        return _latest


def record_probe(*, misses: int, response_seconds: float) -> None:
    """Publish the sample and queue its log line. No I/O: a blocked log handler must not stop the
    watchdog thread, so the caller runs :func:`write_log` in a worker with a time limit."""
    global _latest
    sample = ProbeSnapshot(misses, response_seconds)
    with _lock:
        previous, _latest = _latest, sample
        if misses:
            _pending.append((logging.WARNING, 'Gateway event loop liveness probe timed out: '
                             'consecutive_misses=%d response_seconds=%.3f', (misses, response_seconds)))
        elif previous is not None and previous.misses:
            _pending.append((logging.INFO, 'Gateway event loop liveness recovered after %d missed probe(s)',
                             (previous.misses,)))


def needs_writer() -> bool:
    """True when lines wait and no writer runs; a writer that hangs thus never gets a second one."""
    with _lock:
        return bool(_pending) and not _writer_runs()


def write_log() -> None:
    """Log the queued lines in sequence. Can block on a log handler; one writer at a time."""
    global _writer
    mark = (os.getpid(), object())
    with _lock:
        if _writer_runs():
            return
        _writer = mark
    try:
        while True:
            with _lock:
                if not _pending:
                    # Cleared under the same lock as the empty check: a line queued after it
                    # gets a new writer.
                    _writer = None
                    return
                level, message, args = _pending.popleft()
            with contextlib.suppress(Exception):
                logger.log(level, message, *args)
    finally:
        with _lock:
            if _writer is mark:
                _writer = None
