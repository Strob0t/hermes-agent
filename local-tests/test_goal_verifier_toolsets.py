"""goals.judge.verifier_toolsets: ``read`` gives the verifier read tools on a turn that has none."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent.subagent_lifecycle import (
    SubagentLaunchRequest,
    SubagentLifecycleError,
    SubagentLifecycleService,
)

WEBHOOK_PARENT = SimpleNamespace(session_id="parent-hook", enabled_toolsets=["hermes-webhook"])
VERDICT = '{"verdict": "done", "reason": "saw the file"}'


def _config(monkeypatch, mode):
    judge = {} if mode is None else {"verifier_toolsets": mode}
    monkeypatch.setattr("hermes_cli.config.load_config", lambda *a, **k: {"goals": {"judge": judge}})


class _CapturingService:
    """Records the launch request; the lifecycle service under test is exercised separately."""

    def __init__(self):
        self.requests = []

    def launch(self, request):
        self.requests.append(request)
        return "h"

    def wait(self, handle, timeout_seconds=None):
        return SimpleNamespace(completed=True)

    def result(self, handle):
        return SimpleNamespace(summary=VERDICT)


class _FakeChild:
    _subagent_id = "sa-fake"
    _delegate_role = "leaf"
    _delegate_depth = 1
    provider = "test"
    model = "test-model"


@pytest.fixture
def real_service(monkeypatch):
    seen = {}

    def build(**kwargs):
        seen["toolsets"] = kwargs.get("toolsets")
        return _FakeChild()

    def run(_index, _goal, _child, _parent):
        return {"status": "completed", "summary": VERDICT, "api_calls": 1, "duration_seconds": 0.0}

    monkeypatch.setattr("tools.delegate_tool._build_child_agent", build)
    monkeypatch.setattr("tools.delegate_tool._run_single_child", run)
    return SubagentLifecycleService(lambda: WEBHOOK_PARENT), seen


def test_read_mode_webhook_parent_gets_file_and_terminal_and_verdict(monkeypatch, real_service):
    from hermes_cli.goal_verifier import run_verifier

    _config(monkeypatch, "read")
    service, seen = real_service
    result = run_verifier("make file x", "done", service=service, parent_agent=WEBHOOK_PARENT)
    assert result is not None and result[0] == "done"
    assert set(seen["toolsets"]) == {"file", "terminal"}


def test_read_mode_request_carries_the_flag_and_both_toolsets(monkeypatch):
    from hermes_cli.goal_verifier import run_verifier

    _config(monkeypatch, "read")
    service = _CapturingService()
    run_verifier("g", "c", service=service, parent_agent=WEBHOOK_PARENT)
    request = service.requests[0]
    assert set(request.allowed_toolsets) == {"file", "terminal"}
    assert request.grant_read_toolsets is True and request.read_only_tools


@pytest.mark.parametrize("mode", ["inherit", None])
def test_inherit_mode_webhook_parent_has_no_read_toolsets(monkeypatch, mode):
    from hermes_cli.goal_verifier import run_verifier

    _config(monkeypatch, mode)
    service = _CapturingService()
    assert run_verifier("g", "c", service=service, parent_agent=WEBHOOK_PARENT) is None
    assert service.requests == []


def _dispatch(tool_name, args):
    from hermes_cli.plugins import _get_pre_tool_call_directive_details

    return _get_pre_tool_call_directive_details(tool_name, args)


def test_read_mode_child_cannot_write_file_or_patch():
    from agent.subagent_lifecycle import _read_only_dispatch
    from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

    with _read_only_dispatch(tuple(sorted(VERIFIER_READ_TOOLS))):
        assert _dispatch("write_file", {"path": "x", "content": "y"}).action == "block"
        assert _dispatch("patch", {"path": "x"}).action == "block"
        assert _dispatch("read_file", {"path": "x"}).action != "block"


def test_read_mode_terminal_mutation_blocked_and_read_allowed(tmp_path):
    from agent.subagent_lifecycle import _read_only_dispatch
    from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

    target = tmp_path / "x"
    readable = tmp_path / "r.txt"
    readable.write_text("hello")
    with _read_only_dispatch(tuple(sorted(VERIFIER_READ_TOOLS))):
        assert _dispatch("terminal", {"command": f"touch {target}"}).action == "block"
        assert _dispatch("terminal", {"command": f"echo hi > {target}"}).action == "block"
        assert _dispatch("terminal", {"command": f"cat {readable}"}).action != "block"
        assert _dispatch("terminal", {"command": "ls /tmp && git log -1"}).action != "block"
    assert not target.exists()
    assert _dispatch("terminal", {"command": f"touch {target}"}).action != "block"


def test_normal_launch_still_cannot_broaden_parent_toolsets():
    service = SubagentLifecycleService(lambda: WEBHOOK_PARENT)
    with pytest.raises(SubagentLifecycleError, match="broaden"):
        service.launch(SubagentLaunchRequest(goal="g", allowed_toolsets=("file", "terminal")))
    with pytest.raises(SubagentLifecycleError, match="only together with read_only_tools"):
        service.launch(SubagentLaunchRequest(goal="g", allowed_toolsets=("file",), grant_read_toolsets=True))
    with pytest.raises(SubagentLifecycleError, match="only file and terminal"):
        service.launch(SubagentLaunchRequest(
            goal="g", allowed_toolsets=("web",), read_only_tools=("terminal",), grant_read_toolsets=True))
