"""GatewayRunner._clear_goal_pending_continuations (gateway/run_busy.py) removes goal continuations
from the slot and from the overflow list and keeps real /queue events, in order."""
import os
import tempfile
import unittest

from unittest.mock import MagicMock, patch

_HOME = tempfile.mkdtemp(prefix="hermes-home-")
_ENV = patch.dict(os.environ, {"HERMES_HOME": _HOME})

SK = "telegram:user:1"


def setUpModule():
    global BasePlatformAdapter, Platform, PlatformConfig, MessageEvent, MessageType, GatewayRunner
    global StubAdapter
    _ENV.start()
    from gateway.platforms.base import BasePlatformAdapter, Platform, PlatformConfig
    from gateway.platforms.event import MessageEvent, MessageType
    from gateway.run import GatewayRunner

    class StubAdapter(BasePlatformAdapter):
        def __init__(self):
            super().__init__(PlatformConfig(enabled=True, token="test"), Platform.TELEGRAM)

        async def connect(self, *, is_reconnect=False):
            return True

        async def disconnect(self):
            self._mark_disconnected()

        async def send(self, chat_id, content, reply_to=None, metadata=None):
            raise AssertionError("queueing must not send")

        async def get_chat_info(self, chat_id):
            return {"id": chat_id, "type": "dm"}


def tearDownModule():
    _ENV.stop()


def _source():
    return MagicMock(chat_id="123", platform=Platform.TELEGRAM, profile=None)


def queue_item(text):
    return MessageEvent(text=text, message_type=MessageType.TEXT, source=_source(), message_id=text)


def continuation():
    return MessageEvent(text="[Continuing toward your standing goal]\nGoal: ship it",
                        message_type=MessageType.TEXT, source=_source(), internal=True)


class PauseKeepsQueueTest(unittest.TestCase):
    def setUp(self):
        self.runner = GatewayRunner.__new__(GatewayRunner)
        self.runner._BUSY_QUEUE_MAX_PENDING = 5
        self.adapter = StubAdapter()
        self.runner._delivery_adapter_for = lambda source: self.adapter

    def fill(self, *events):
        for event in events:
            self.runner._enqueue_fifo(SK, event, self.adapter)

    def texts(self):
        slot = self.adapter._pending_messages.get(SK)
        head = [slot.text] if slot is not None else []
        return head + [e.text for e in self.runner._session_state(SK).conversation.queued_events]

    def test_continuation_in_slot_is_removed_and_queue_item_stays(self):
        self.fill(continuation(), queue_item("real-queue-1"))
        self.assertEqual(len(self.texts()), 2)
        removed = self.runner._clear_goal_pending_continuations(SK, self.adapter)
        self.assertEqual(removed, 1)
        self.assertEqual(self.texts(), ["real-queue-1"])

    def test_continuation_in_overflow_is_removed_and_queue_items_stay(self):
        self.fill(queue_item("real-queue-1"), continuation(), queue_item("real-queue-2"))
        removed = self.runner._clear_goal_pending_continuations(SK, self.adapter)
        self.assertEqual(removed, 1)
        self.assertEqual(self.texts(), ["real-queue-1", "real-queue-2"])

    def test_only_queue_items_remove_nothing(self):
        self.fill(queue_item("real-queue-1"), queue_item("real-queue-2"))
        self.assertEqual(self.runner._clear_goal_pending_continuations(SK, self.adapter), 0)
        self.assertEqual(self.texts(), ["real-queue-1", "real-queue-2"])


if __name__ == "__main__":
    unittest.main()
