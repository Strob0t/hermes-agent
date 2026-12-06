"""D3 (R3): ``goals.judge.verifier_toolsets: read`` must not give the child tools the parent lacks."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent.subagent_lifecycle import (
    SubagentLaunchRequest,
    SubagentLifecycleError,
    SubagentLifecycleService,
)

WEBHOOK_PARENT = SimpleNamespace(session_id="parent-hook", enabled_toolsets=["hermes-webhook"])


class _FakeChild:
    _subagent_id = "sa-fake"
    _delegate_role = "leaf"
    _delegate_depth = 1
    provider = "test"
    model = "test-model"


class TestD3VerifierToolsets(unittest.TestCase):
    def test_d3_read_grant_cannot_broaden_the_parent_toolsets(self):
        """R3: children never gain tools the parent lacks; the grant must be rejected or intersected."""
        seen = {}

        def build(**kwargs):
            seen["toolsets"] = kwargs.get("toolsets")
            return _FakeChild()

        def run(_index, _goal, _child, _parent):
            return {"status": "completed", "summary": "{}", "api_calls": 1, "duration_seconds": 0.0}

        service = SubagentLifecycleService(lambda: WEBHOOK_PARENT)
        request = SubagentLaunchRequest(
            goal="g", allowed_toolsets=("file", "terminal"),
            read_only_tools=("read_file", "terminal"), grant_read_toolsets=True)
        with patch("tools.delegate_tool._build_child_agent", build), \
                patch("tools.delegate_tool._run_single_child", run):
            try:
                handle = service.launch(request)
                service.wait(handle, timeout_seconds=5)
            except SubagentLifecycleError:
                return

        parent = {"hermes-webhook"}
        child = set(seen.get("toolsets") or ())
        assert child <= parent, (
            f"R3: the child got toolsets {sorted(child - parent)} that the parent turn "
            f"{sorted(parent)} lacks")
