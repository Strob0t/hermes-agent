"""An interrupted MCP call waits for the cancelled coroutine to clean up before it reports the interrupt."""
import asyncio
import threading
import time

import pytest

from tools.context import set_interrupt
from tools.mcp import runtime
from tools.mcp.models import get_runtime_store


def test_interrupt_waits_for_cancellation_cleanup():
    store = get_runtime_store()
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    cleanup_done = threading.Event()

    async def slow_cleanup_call():
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            await asyncio.sleep(0.2)
            cleanup_done.set()
            raise

    waiter_tid = threading.current_thread().ident
    with store.lock:
        old_loop, old_thread = store.loop, store.thread
        store.loop, store.thread = loop, thread

    def interrupt_soon():
        time.sleep(0.05)
        set_interrupt(True, waiter_tid)

    threading.Thread(target=interrupt_soon, daemon=True).start()
    try:
        with pytest.raises(InterruptedError, match="User sent a new message"):
            runtime._run_on_mcp_loop(slow_cleanup_call(), timeout=2)
        assert cleanup_done.is_set()
    finally:
        set_interrupt(False, waiter_tid)
        with store.lock:
            store.loop, store.thread = old_loop, old_thread
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()
