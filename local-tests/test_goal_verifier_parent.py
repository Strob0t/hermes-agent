"""P4: the verifier judge gets the finished turn's agent as the parent of its read-only child.

Every goal loop judges AFTER the turn, so ``bind_subagent_parent`` (agent/turn_facade.py) is already
unwound and the bound parent is None there. Without ``parent_agent`` the verifier therefore always
fell back to the LLM judge and ``goals.judge.mode: verifier`` never ran live.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))

    from hermes_cli import goals

    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


def _write_config(home, mode: str) -> None:
    (home / "config.yaml").write_text(f"goals:\n  judge:\n    mode: {mode}\n", encoding="utf-8")


class _ParentProbeService:
    """Records the parent the lifecycle contextvar resolves to at launch time."""

    def __init__(self, summary: str):
        self._summary = summary
        self.seen_parents: list = []

    def launch(self, request):
        from agent.subagent_lifecycle import get_active_subagent_parent

        self.seen_parents.append(get_active_subagent_parent())
        return {"subagent_id": "verifier-parent-probe"}

    def wait(self, handle, *, timeout_seconds=None):
        return SimpleNamespace(completed=True, timed_out=False)

    def result(self, handle):
        return SimpleNamespace(summary=self._summary)


class _FakeAgent:
    """A parent agent: weakref-able and granting both verifier read toolsets."""

    enabled_toolsets = ("file", "terminal")


def _active_manager(home, goal: str = "write /tmp/report.txt"):
    from hermes_cli.goals import GoalManager

    mgr = GoalManager(session_id="verifier-parent-session")
    mgr.set(goal)
    return mgr


def test_handed_in_parent_is_bound_for_the_child_launch(hermes_home):
    """(a) mode verifier + NO bound parent: the handed-in agent reaches the launch bound."""
    from agent.subagent_lifecycle import get_active_subagent_parent
    from hermes_cli import goal_verifier

    assert get_active_subagent_parent() is None  # post-turn scope, as every goal loop sees it
    parent = _FakeAgent()
    service = _ParentProbeService(json.dumps({"verdict": "done", "reason": "report.txt exists"}))

    out = goal_verifier.run_verifier(
        "write /tmp/report.txt", "I wrote it.", service=service, parent_agent=parent,
    )

    assert service.seen_parents == [parent]
    assert out is not None and out[0] == "done"


def test_evaluate_after_turn_uses_the_parent_instead_of_the_judge(hermes_home):
    """(a) end to end through GoalManager: the verifier decides, the LLM judge is never called."""
    _write_config(hermes_home, "verifier")
    from agent import subagent_lifecycle
    from hermes_cli import goals

    mgr = _active_manager(hermes_home)
    parent = _FakeAgent()
    service = _ParentProbeService(json.dumps({"verdict": "done", "reason": "checked on disk"}))

    # run_verifier imports the service class lazily from its own module.
    with (patch.object(subagent_lifecycle, "SubagentLifecycleService", return_value=service),
          patch.object(goals, "judge_goal") as judge):
        decision = mgr.evaluate_after_turn("I wrote it.", parent_agent=parent)

    judge.assert_not_called()
    assert service.seen_parents == [parent]
    assert decision["verdict"] == "done"
    assert "checked on disk" in decision["reason"]


def test_llm_mode_ignores_parent_agent(hermes_home):
    """(b) the default judge path is unchanged: the judge runs, the verifier does not."""
    _write_config(hermes_home, "llm")
    from hermes_cli import goal_verifier, goals

    mgr = _active_manager(hermes_home)
    verdict = ("done", "the judge rated it done", False, None, False)

    with (patch.object(goals, "judge_goal", return_value=verdict) as judge,
          patch.object(goal_verifier, "run_verifier") as run_verifier):
        decision = mgr.evaluate_after_turn("I wrote it.", parent_agent=_FakeAgent())

    judge.assert_called_once()
    run_verifier.assert_not_called()
    assert decision["reason"] == "the judge rated it done"


def test_missing_parent_fallback_logs_at_info(hermes_home, caplog):
    """(c) the opt-in mode's fallback is visible without debug logging."""
    from hermes_cli import goal_verifier

    with caplog.at_level(logging.INFO, logger="hermes_cli.goal_verifier"):
        out = goal_verifier.run_verifier("write /tmp/report.txt", "I wrote it.")

    assert out is None
    records = [r for r in caplog.records if "no bound parent" in r.getMessage()]
    assert records and records[0].levelno == logging.INFO


def test_no_read_toolsets_fallback_logs_at_info(hermes_home, caplog):
    """(c) same for a parent that grants none of the verifier's read toolsets."""
    from hermes_cli import goal_verifier

    parent = SimpleNamespace(enabled_toolsets=("web",))
    with caplog.at_level(logging.INFO, logger="hermes_cli.goal_verifier"):
        out = goal_verifier.run_verifier(
            "write /tmp/report.txt", "I wrote it.", parent_agent=parent,
        )

    assert out is None
    records = [r for r in caplog.records if "no read toolsets" in r.getMessage()]
    assert records and records[0].levelno == logging.INFO


def test_bound_parent_still_works_without_parent_agent(hermes_home):
    """The old behavior stays: an active binding is used when no parent is handed in."""
    from agent.subagent_lifecycle import bind_subagent_parent
    from hermes_cli import goal_verifier

    parent = _FakeAgent()
    service = _ParentProbeService(json.dumps({"verdict": "continue", "reason": "nothing on disk"}))

    with bind_subagent_parent(parent):
        out = goal_verifier.run_verifier("write /tmp/report.txt", "I wrote it.", service=service)

    assert service.seen_parents == [parent]
    assert out is not None and out[0] == "continue"


class _RecordingManager:
    """Captures the ``parent_agent`` a caller passes to ``evaluate_after_turn``."""

    def __init__(self):
        self.parent_agents: list = []

    def is_active(self):
        return True

    def evaluate_after_turn(self, _last_response, **kwargs):
        self.parent_agents.append(kwargs.get("parent_agent"))
        return {"status": "done", "should_continue": False, "continuation_prompt": None,
                "verdict": "done", "reason": "ok", "message": ""}


def test_api_server_inline_loop_passes_its_turn_agent(hermes_home, monkeypatch):
    """Wiring: the inline api_server loop hands the turn's ``agent_ref[0]`` on."""
    import asyncio

    from gateway.platforms.api_server_goals import make_goal_run_agent
    from hermes_cli import goals

    (hermes_home / "config.yaml").write_text("goals:\n  api_server: inline\n", encoding="utf-8")
    sid = "api-parent-session"
    agent = _FakeAgent()

    class _Adapter:
        async def _run_agent(self, **kw):
            ref = kw.get("agent_ref")
            if isinstance(ref, list) and ref:
                ref[0] = agent
            return {"final_response": "done it", "messages": [], "session_id": sid}, {}

        async def _conversation_history_for_session(self, _sid):
            return []

    run = make_goal_run_agent(_Adapter())
    assert run is not None
    recorder = _RecordingManager()

    with patch.object(goals, "GoalManager", return_value=recorder):
        asyncio.run(run(user_message="keep going", conversation_history=[], session_id=sid,
                        agent_ref=[None]))

    assert recorder.parent_agents == [agent]


def test_prompt_turn_passes_its_session_agent(hermes_home):
    """Wiring: the TUI hook hands ``session['agent']`` on."""
    from tui_gateway import prompt_turn

    agent = _FakeAgent()
    recorder = _RecordingManager()
    session = {"session_key": "tui-parent-session", "agent": agent}

    # The recorder reports an empty ``message``, so the hook never reaches ``_emit`` (a server.py
    # global that only exists after ``bind_module``).
    with (patch.object(prompt_turn, "_active_goal_manager", return_value=recorder),
          patch.object(prompt_turn, "_is_successful_goal_turn", return_value=True),
          patch.object(prompt_turn, "_plan_goal_compression_recovery", return_value=(None, None))):
        prompt_turn._goal_followup_after_turn("sid", session, {}, "ok", "the worker's claim")

    assert recorder.parent_agents == [agent]
