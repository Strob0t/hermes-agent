"""A read-only child never starts on a runtime that runs its own tools: the dispatch whitelist
cannot reach them. Only the child is fake; ``launch`` and ``run_verifier`` are real."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent.subagent_lifecycle import (
    _REGISTRY,
    SubagentLaunchRequest,
    SubagentLifecycleError,
    SubagentLifecycleService,
)
from agent.subagents import spawn
from hermes_cli import goal_verifier

REFUSED = {
    "codex_app_server": ("openai-codex", "https://chatgpt.com/backend-api/codex", "codex_app_server"),
    "acp": ("copilot-acp", "acp://copilot", "chat_completions"),
}
STARTS = {
    "custom": ("custom", "http://localhost:8000/v1", "chat_completions"),
    "openai": ("openai", "https://api.openai.com/v1", "chat_completions"),
    "anthropic": ("anthropic", "https://api.anthropic.com", "anthropic_messages"),
    "moa": ("moa", "moa://local", "chat_completions"),
}


class _Parent:
    enabled_toolsets = ("file", "terminal")
    session_id = "agent-provider-parent"

    def __init__(self):
        self._active_children = []


class _Child:
    model = "fake-model"

    def __init__(self, provider, base_url, api_mode):
        self.provider, self.base_url, self.api_mode = provider, base_url, api_mode
        self._subagent_id = f"agent-provider-{id(self)}"
        self.closed = False
        self.ran = False

    def close(self):
        self.closed = True


@pytest.fixture
def harness(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / ".hermes"))
    h = SimpleNamespace(parent=_Parent(), children=[], runtime=None)

    def build(**kwargs):
        child = _Child(*h.runtime)
        kwargs["parent_agent"]._active_children.append(child)
        h.children.append(child)
        return child

    def run(task_index, goal, child, parent):
        child.ran = True
        return {"status": "completed", "summary": '{"verdict": "done", "reason": "seen"}'}

    monkeypatch.setattr(spawn, "_build_child_agent", build)
    monkeypatch.setattr(spawn, "_run_child_lifecycle", run)
    return h


def _request(**fields):
    return SubagentLaunchRequest(goal="check the file", **fields)


def _assert_released(h, correlation_id=None):
    child = h.children[-1]
    assert child.closed and not child.ran
    assert h.parent._active_children == []
    assert child._subagent_id not in _REGISTRY.records
    assert (h.parent.session_id, correlation_id or "") not in _REGISTRY.correlations


def _run_to_end(h, **fields):
    service = SubagentLifecycleService(lambda: h.parent)
    handle = service.launch(_request(**fields))
    assert service.wait(handle, timeout_seconds=30).completed
    assert h.children[-1].ran


@pytest.mark.parametrize("runtime", REFUSED)
def test_read_only_launch_is_refused_and_the_child_released(harness, runtime):
    harness.runtime = REFUSED[runtime]
    service = SubagentLifecycleService(lambda: harness.parent)

    with pytest.raises(SubagentLifecycleError):
        service.launch(_request(read_only_tools=("read_file",), correlation_id=runtime))

    _assert_released(harness, runtime)


@pytest.mark.parametrize("runtime", REFUSED)
def test_run_verifier_falls_back_on_a_refused_runtime(harness, runtime):
    harness.runtime = REFUSED[runtime]

    out = goal_verifier.run_verifier("check the file", "I did it.", parent_agent=harness.parent)

    assert out is None
    _assert_released(harness)


@pytest.mark.parametrize("runtime", STARTS)
def test_read_only_child_starts_on_a_hermes_dispatched_runtime(harness, runtime):
    harness.runtime = STARTS[runtime]

    _run_to_end(harness, read_only_tools=("read_file",))


@pytest.mark.parametrize("runtime", REFUSED)
def test_child_without_read_only_tools_starts(harness, runtime):
    harness.runtime = REFUSED[runtime]

    _run_to_end(harness)
