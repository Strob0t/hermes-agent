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


_WRITE_CALLS = (("write_file", {"path": "x"}), ("patch", {"path": "x"}), ("terminal", {"command": "touch x"}))


class _ConversingChild:
    """A child agent whose conversation asks dispatch about each tool, in the thread that runs it."""

    _subagent_id = "sa-readonly"
    _delegate_role = "leaf"
    _delegate_depth = 1
    provider = "test"
    model = "test-model"
    session_id = "child-readonly"

    def __init__(self, *, raises=False):
        self.raises = raises
        self.actions = {}
        self.approval_callback = None
        self.thread = None

    def get_activity_summary(self):
        return {"api_call_count": 1}

    def run_conversation(self, **_kwargs):
        from hermes_cli.plugins import _get_pre_tool_call_directive_details
        from tools.terminal_tool import _get_approval_callback

        self.thread = threading.current_thread()
        self.approval_callback = _get_approval_callback()
        for tool, args in (*_WRITE_CALLS, ("read_file", {"path": "x"})):
            self.actions[tool] = _get_pre_tool_call_directive_details(tool, args).action
        if self.raises:
            raise RuntimeError("child blew up")
        return {"final_response": "ok", "completed": True, "api_calls": 1, "messages": []}


def _launch(child, read_only_tools):
    """Launch *child* through the real lifecycle, down to ``await_child``; only its construction is faked."""
    from agent.subagent_lifecycle import SubagentLaunchRequest, SubagentLifecycleService

    parent = SimpleNamespace(session_id="parent-readonly", enabled_toolsets=["file", "terminal"])
    service = SubagentLifecycleService(lambda: parent)
    with patch("agent.subagents.spawn._build_child_agent", lambda **_kwargs: child):
        handle = service.launch(SubagentLaunchRequest(
            goal="g", allowed_toolsets=("file", "terminal"), read_only_tools=read_only_tools))
        assert service.wait(handle, timeout_seconds=60).completed
    return service.result(handle)


class TestChildConversationThread:
    """``await_child`` runs the conversation in a second pool, which the lifecycle's whitelist must reach."""

    def test_writes_are_refused_in_the_conversation_thread(self):
        from agent.subagents.config import _get_subagent_approval_callback
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        child = _ConversingChild()
        result = _launch(child, tuple(sorted(VERIFIER_READ_TOOLS)))

        assert result.error_message is None
        assert child.actions == {"write_file": "block", "patch": "block", "terminal": "block", "read_file": None}
        assert child.approval_callback is _get_subagent_approval_callback()

    def test_child_without_read_only_tools_stays_free(self):
        child = _ConversingChild()
        _launch(child, None)

        assert child.actions == {"write_file": None, "patch": None, "terminal": None, "read_file": None}

    def _whitelist_after(self, child):
        """What dispatch says to write_file on the pool thread once the child's task has ended there."""
        from agent import daemon_pool
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        after = []

        class _ProbedPool(daemon_pool.DaemonThreadPoolExecutor):
            def submit(self, fn, /, *args, **kwargs):
                future = super().submit(fn, *args, **kwargs)
                after.append(super().submit(
                    lambda: (threading.current_thread(), _dispatch_action("write_file").action)))
                return future

        with patch.object(daemon_pool, "DaemonThreadPoolExecutor", _ProbedPool):
            _launch(child, tuple(sorted(VERIFIER_READ_TOOLS)))
        thread, action = after[0].result(timeout=30)
        assert child.actions["write_file"] == "block"
        assert thread is child.thread
        return action

    def test_pool_thread_has_no_whitelist_after_the_child(self):
        assert self._whitelist_after(_ConversingChild()) is None

    def test_pool_thread_has_no_whitelist_after_a_child_that_raises(self):
        assert self._whitelist_after(_ConversingChild(raises=True)) is None
