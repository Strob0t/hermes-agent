"""The verifier child is read-only at dispatch: write tools are refused in the thread that runs it."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch


@contextmanager
def _thread_whitelist(allowed):
    from hermes_cli.plugins import clear_thread_tool_whitelist, set_thread_tool_whitelist

    set_thread_tool_whitelist(set(allowed), deny_msg_fmt="denied {tool_name}")
    try:
        yield
    finally:
        clear_thread_tool_whitelist()


def _dispatch_action(tool_name):
    from hermes_cli.plugins import _get_pre_tool_call_directive_details

    return _get_pre_tool_call_directive_details(tool_name, {})


def _record():
    from agent.subagent_lifecycle import (
        PUBLIC_CONTRACT_VERSION,
        SubagentHandle,
        SubagentState,
        _Record,
    )

    handle = SubagentHandle(
        PUBLIC_CONTRACT_VERSION, "readonly-1", "parent-1", None, 1.0, None, None, "leaf", 1, "cap"
    )
    return _Record(handle, SubagentState.PENDING, 1.0, agent=SimpleNamespace())


def _observing_child(observed, *, raises=False):
    """Fake ``_run_child_lifecycle`` that records what dispatch does to it while it runs."""

    def _child(task_index, goal, child_agent, parent):
        observed["write_file"] = _dispatch_action("write_file").action
        observed["patch"] = _dispatch_action("patch").action
        observed["read_file"] = _dispatch_action("read_file").action
        observed["thread"] = threading.current_thread().name
        if raises:
            raise RuntimeError("child blew up")
        return {"status": "completed", "summary": "ok"}

    return _child


def _run_in_thread(read_only_tools, observed, *, raises=False):
    """Run ``_run`` in its own thread, as ``_EXECUTOR`` does, and surface thread errors."""
    from agent.subagent_lifecycle import SubagentLifecycleService

    service = SubagentLifecycleService(lambda: None)
    record = _record()
    errors = []

    def _runner():
        try:
            service._run(record, "goal", None, read_only_tools)
        except Exception as exc:  # pragma: no cover - reported by the assertion below  # health: allow BLE001 -- best-effort fork boundary: a failure falls back to the documented default and never breaks the turn
            errors.append(exc)

    with patch("agent.subagents.spawn._run_child_lifecycle", _observing_child(observed, raises=raises)):
        thread = threading.Thread(target=_runner, name="test-lifecycle-worker")
        thread.start()
        thread.join(30)

    assert not thread.is_alive(), "the child thread did not finish"
    assert not errors, f"_run rejected the read-only launch: {errors!r}"
    return record


class TestDispatchCheck:
    def test_read_only_whitelist_refuses_write_tools_and_permits_reads(self):
        """With the verifier whitelist active, write_file/patch are blocked and reads are not."""
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        with _thread_whitelist(VERIFIER_READ_TOOLS):
            for tool in ("write_file", "patch", "process_manage", "delegate_task"):
                directive = _dispatch_action(tool)
                assert directive.action == "block", f"{tool} was not refused"
                assert tool in (directive.message or "")
            for tool in ("read_file", "search_files", "terminal"):
                assert _dispatch_action(tool).action != "block", f"{tool} must stay available"

    def test_no_whitelist_blocks_nothing(self):
        """Sanity: without a whitelist the same check lets write_file through."""
        assert _dispatch_action("write_file").action != "block"


class TestVerifierLaunchIsReadOnly:
    def test_run_verifier_requests_the_read_only_tool_set(self):
        """run_verifier asks the lifecycle for the read-only tools, not just read toolsets."""
        from hermes_cli import goal_verifier

        class _Service:
            def __init__(self):
                self.requests = []

            def launch(self, request):
                self.requests.append(request)
                return {"subagent_id": "fake-1"}

            def wait(self, handle, *, timeout_seconds=None):
                return SimpleNamespace(completed=True, timed_out=False)

            def result(self, handle):
                return SimpleNamespace(summary=json.dumps({"verdict": "done", "reason": "seen"}))

        service = _Service()
        out = goal_verifier.run_verifier("check /tmp/x", "I did it.", service=service)

        assert out is not None
        request = service.requests[0]
        assert set(request.read_only_tools or ()) == set(goal_verifier.VERIFIER_READ_TOOLS)
        assert "write_file" not in set(request.read_only_tools or ())

    def test_whitelist_is_active_in_the_thread_that_runs_the_child(self):
        """The whitelist is thread-local, so it must be applied in the worker thread itself."""
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        observed = {}
        _run_in_thread(tuple(sorted(VERIFIER_READ_TOOLS)), observed)

        assert observed["thread"] == "test-lifecycle-worker"
        assert observed["write_file"] == "block"
        assert observed["patch"] == "block"
        assert observed["read_file"] != "block"

    def test_launch_without_the_field_keeps_every_tool(self):
        """A normal launch passes no read-only set, so dispatch is unchanged for it."""
        observed = {}
        _run_in_thread(None, observed)

        assert observed["write_file"] != "block"
        assert observed["patch"] != "block"
        assert observed["read_file"] != "block"


class TestWhitelistIsCleared:
    def test_cleared_after_a_normal_child_run(self):
        """The worker threads are reused, so the whitelist must not outlive the child."""
        from agent.subagent_lifecycle import SubagentLifecycleService
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        observed = {}
        service = SubagentLifecycleService(lambda: None)
        with patch("agent.subagents.spawn._run_child_lifecycle", _observing_child(observed)):
            service._run(_record(), "goal", None, tuple(sorted(VERIFIER_READ_TOOLS)))

        assert observed["write_file"] == "block"
        assert _dispatch_action("write_file").action != "block"

    def test_cleared_when_the_child_raises(self):
        """Same guarantee on the error path: _run swallows the error, the whitelist still goes."""
        from agent.subagent_lifecycle import SubagentLifecycleService, SubagentState
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        observed = {}
        service = SubagentLifecycleService(lambda: None)
        record = _record()
        with patch("agent.subagents.spawn._run_child_lifecycle", _observing_child(observed, raises=True)):
            service._run(record, "goal", None, tuple(sorted(VERIFIER_READ_TOOLS)))

        assert observed["write_file"] == "block"
        assert record.state is SubagentState.FAILED
        assert _dispatch_action("write_file").action != "block"
