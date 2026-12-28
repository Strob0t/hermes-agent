"""The durable turn text is read only when the wire text does not match a row."""
from types import SimpleNamespace

from agent.compaction.turn.preflight_flow import _reanchor, late_durable_text
from agent.turn_iteration_prep import _anchors_current_turn


def test_a_wire_text_match_does_not_read_the_durable_text():
    agent = SimpleNamespace(_current_turn_message_uid=None, _persist_user_message_idx=9)
    messages = [{"role": "user", "content": "old"}, {"role": "user", "content": "ask"}]

    assert _reanchor(agent, messages, "ask") == 1
    assert agent._persist_user_message_idx == 1
    assert _anchors_current_turn(messages, 1, "ask", None, durable_text=late_durable_text(agent))


def test_a_necessary_durable_text_is_read_one_time_and_found():
    reads = []

    class Agent:
        _current_turn_message_uid = None
        _persist_user_message_idx = -1

        @property
        def _persist_user_message_override(self):
            reads.append(1)
            return "durable ask"

    agent = Agent()
    messages = [
        {"role": "user", "content": "durable ask"},
        {"role": "user", "content": "pre-stop nudge", "_pre_stop_synthetic": True},
        {"role": "user", "content": "other"},
    ]

    assert _reanchor(agent, messages, "wire ask") == 0
    assert len(reads) == 1
    assert _anchors_current_turn(messages, 0, "wire ask", None, durable_text=late_durable_text(agent))
    assert not _anchors_current_turn(messages, 2, "wire ask", None, durable_text=late_durable_text(agent))
    assert len(reads) == 3
