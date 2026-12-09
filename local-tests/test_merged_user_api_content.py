"""Merged user turns keep the api_content sidecar (replay resends the injected context)."""
from agent.turn_context import substitute_api_content
from session_rules.turns import repair_message_sequence


def test_repair_merge_keeps_injected_context_for_replay():
    messages = [
        {"role": "user", "content": "first question", "api_content": "first question\n\nrecalled memory"},
        {"role": "user", "content": "job finished"},
        {"role": "user", "content": "@file:a.wav", "api_content": "@file:a.wav\n\ntranscript"},
    ]
    assert repair_message_sequence(None, messages) == 2
    row = messages[0]
    assert row["content"] == "first question\n\njob finished\n\n@file:a.wav"
    substitute_api_content(row)
    assert row["content"] == "first question\n\nrecalled memory\n\njob finished\n\n@file:a.wav\n\ntranscript"


def test_merge_without_sidecars_adds_none():
    messages = [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]
    assert repair_message_sequence(None, messages) == 1
    assert messages[0]["content"] == "a\n\nb"
    assert "api_content" not in messages[0]
