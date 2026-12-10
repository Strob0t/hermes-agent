"""The managed-worker hello deadline follows the handshake cost the profile recently paid."""
import asyncio
import subprocess
import sys
import time

import pytest

from gateway import session_managed_worker as smw


class _Authority:
    _managed_hello_costs: list


CHILD = r"""
import json, sys, time
time.sleep(float(sys.argv[1]))
sys.stdout.buffer.write((json.dumps({'type': 'hello'}) + '\n').encode()); sys.stdout.buffer.flush()
"""


def test_default_deadline_is_the_floor():
    assert smw._hello_deadline_seconds(_Authority()) == float(smw.HELLO_SECONDS)


def test_slow_handshakes_raise_the_deadline_within_bounds():
    authority = _Authority()
    smw._record_hello_cost(authority, 95.0)
    assert smw._hello_deadline_seconds(authority) == 95.0 * smw.HELLO_DEADLINE_MARGIN
    smw._record_hello_cost(authority, 100000.0)
    assert smw._hello_deadline_seconds(authority) == smw.HELLO_DEADLINE_CEILING


def test_only_recent_costs_count():
    authority = _Authority()
    smw._record_hello_cost(authority, 95.0)
    for _ in range(smw.HELLO_COST_WINDOW):
        smw._record_hello_cost(authority, 1.0)
    assert len(authority._managed_hello_costs) == smw.HELLO_COST_WINDOW
    assert smw._hello_deadline_seconds(authority) == float(smw.HELLO_SECONDS)


@pytest.mark.platforms("linux")
def test_worker_hello_is_awaited_with_the_derived_deadline_and_its_cost_recorded():
    authority = _Authority()
    child = subprocess.Popen([sys.executable, "-c", CHILD, "0.3"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    worker = smw.ManagedWorker(child)

    async def main():
        started = time.monotonic()
        hello = await worker.next_frame(smw._hello_deadline_seconds(authority), ack=0)
        smw._record_hello_cost(authority, time.monotonic() - started)
        return hello

    try:
        assert asyncio.run(main()) == {"type": "hello"}
    finally:
        worker.close()
    assert 0.2 < authority._managed_hello_costs[0] < 5.0
    assert smw._hello_deadline_seconds(authority) == float(smw.HELLO_SECONDS)
