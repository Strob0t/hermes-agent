"""goals.resume_on_start: a goal turn a restart cut off gets exactly 1 continuation.

A turn writes a ``goal:running:<session_id>`` marker into ``state_meta`` while an active goal drives
it and removes it when it ends, so only a process that DIED mid-turn leaves one. The next gateway
start resumes each such marker once, claims it so a second scan queues nothing, and pauses the goal
at ``goals.max_restart_resumes``. Without the key no marker is written and the scan returns 0.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from hermes_cli import goal_restart, goals

ROOT = Path(__file__).resolve().parents[1]
SID = "goal-restart-session"
GOAL = "write the report"
OTHER_BOOT = "0" * 32


class _HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)


def _config(home, **goal_keys) -> None:
    (home / "config.yaml").write_text(json.dumps({"goals": goal_keys}), encoding="utf-8")


def _set_goal(sid: str = SID, *, status: str = "active") -> goals.GoalManager:
    mgr = goals.GoalManager(session_id=sid, default_max_turns=100)
    mgr.set(GOAL)
    if status == "paused":
        mgr.pause()
    elif status == "done":
        mgr.mark_done("the report is written")
    return mgr


def _plant_marker(sid: str = SID, *, boot: str = OTHER_BOOT, platform: str = "telegram",
                  resumes: int = 0) -> None:
    """A marker left behind by a process that died mid-turn."""
    goals._get_session_db().state_meta.set(
        goal_restart.MARKER_PREFIX + sid,
        json.dumps({"session_id": sid, "platform": platform, "boot_id": boot,
                    "started_at": 1.0, "resumes": resumes}))


class _Runner:
    """The runner contract ``resume_interrupted_goals`` drives."""

    def __init__(self, *, resume_pending: bool = False, queue_ok: bool = True):
        entry = SimpleNamespace(session_id=SID, session_key="telegram:dm:1")
        self.session_store = SimpleNamespace(lookup_by_session_id=lambda sid: entry)
        self._running = resume_pending
        self._queue_ok = queue_ok
        self.queued: list[tuple[str, str, str]] = []

    def _is_session_running(self, session_key):
        return self._running

    async def _queue_goal_restart_continuation(self, session_id, platform, prompt):
        self.queued.append((session_id, platform, prompt))
        return self._queue_ok


def _scan(runner, boot: str = "live-boot") -> int:
    return asyncio.run(goal_restart.resume_interrupted_goals(boot, runner))


# ── the marker: written while a goal turn runs, removed when it ends ──


class TestMarker(_HomeCase):
    def test_a_goal_turn_writes_a_marker(self):
        _config(self.home, resume_on_start=True)
        _set_goal()

        marker = goal_restart.note_goal_turn_start(SID, "telegram")

        assert marker is not None
        stored = goal_restart.read_marker(SID)
        assert stored["session_id"] == SID
        assert stored["platform"] == "telegram"
        assert stored["boot_id"] == goal_restart.boot_id()
        assert stored["resumes"] == 0

    def test_the_end_of_the_turn_removes_it(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        goal_restart.note_goal_turn_start(SID, "telegram")

        goal_restart.note_goal_turn_end(SID)

        assert goal_restart.read_marker(SID) is None

    def _check_a_turn_without_an_active_goal_writes_nothing(self, status):
        _config(self.home, resume_on_start=True)
        _set_goal(status=status)

        assert goal_restart.note_goal_turn_start(SID, "telegram") is None
        assert goal_restart.read_marker(SID) is None

    def test_a_turn_without_an_active_goal_writes_nothing_0(self):
        self._check_a_turn_without_an_active_goal_writes_nothing("paused")

    def test_a_turn_without_an_active_goal_writes_nothing_1(self):
        self._check_a_turn_without_an_active_goal_writes_nothing("done")

    def test_a_turn_with_no_goal_at_all_writes_nothing(self):
        _config(self.home, resume_on_start=True)

        assert goal_restart.note_goal_turn_start(SID, "telegram") is None
        assert goal_restart.read_marker(SID) is None

    def test_without_the_key_no_marker_is_written(self):
        _config(self.home)
        _set_goal()

        assert goal_restart.note_goal_turn_start(SID, "telegram") is None
        assert goal_restart.read_marker(SID) is None

    def test_a_missing_session_id_is_a_no_op(self):
        _config(self.home, resume_on_start=True)

        assert goal_restart.note_goal_turn_start("", "telegram") is None
        goal_restart.note_goal_turn_end("")  # must not raise

    def test_a_cleared_marker_reads_as_none(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        goal_restart.note_goal_turn_start(SID, "telegram")
        goal_restart.note_goal_turn_end(SID)

        # The row is still there as the empty string: state_meta has no delete verb.
        assert goals._get_session_db().state_meta.get(goal_restart.MARKER_PREFIX + SID) == ""
        assert goal_restart.read_marker(SID) is None

    def test_unparseable_marker_content_reads_as_none(self):
        _config(self.home, resume_on_start=True)
        goals._get_session_db().state_meta.set(goal_restart.MARKER_PREFIX + SID, "{not json")

        assert goal_restart.read_marker(SID) is None

    def test_a_resumed_turn_carries_its_resume_count_forward(self):
        """The claim of this boot is the turn this process now owns, so its count must survive."""
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker(boot=goal_restart.boot_id(), resumes=2)

        goal_restart.note_goal_turn_start(SID, "telegram")

        assert goal_restart.read_marker(SID)["resumes"] == 2

    def test_a_marker_of_a_dead_boot_does_not_carry_its_count(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker(boot=OTHER_BOOT, resumes=2)

        goal_restart.note_goal_turn_start(SID, "telegram")

        assert goal_restart.read_marker(SID)["resumes"] == 0


# ── the startup scan ─────────────────────────────────────────────────


class TestStartupScan(_HomeCase):
    def test_an_interrupted_goal_turn_gets_one_continuation(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker()
        runner = _Runner()

        assert _scan(runner) == 1
        assert len(runner.queued) == 1
        session_id, platform, prompt = runner.queued[0]
        assert (session_id, platform) == (SID, "telegram")
        assert prompt

    def test_a_second_scan_queues_nothing(self):
        """The claim rebinds the marker to this boot, so the next pass sees a live turn."""
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker()
        runner = _Runner()

        assert _scan(runner, "live-boot") == 1
        assert _scan(runner, "live-boot") == 0
        assert len(runner.queued) == 1

    def test_the_claim_raises_the_resume_count(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker(resumes=1)

        _scan(_Runner(), "live-boot")

        marker = goal_restart.read_marker(SID)
        assert marker["resumes"] == 2
        assert marker["boot_id"] == "live-boot"

    def test_a_marker_of_this_boot_is_a_live_turn(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker(boot="live-boot")
        runner = _Runner()

        assert _scan(runner, "live-boot") == 0
        assert runner.queued == []

    def _check_a_goal_that_is_no_longer_active_is_dropped(self, status):
        _config(self.home, resume_on_start=True)
        _set_goal(status=status)
        _plant_marker()
        runner = _Runner()

        assert _scan(runner) == 0
        assert runner.queued == []
        assert goal_restart.read_marker(SID) is None

    def test_a_goal_that_is_no_longer_active_is_dropped_0(self):
        self._check_a_goal_that_is_no_longer_active_is_dropped("paused")

    def test_a_goal_that_is_no_longer_active_is_dropped_1(self):
        self._check_a_goal_that_is_no_longer_active_is_dropped("done")

    def test_a_session_the_existing_resume_path_owns_is_skipped(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker()
        runner = _Runner(resume_pending=True)

        assert _scan(runner) == 0
        assert runner.queued == []
        assert goal_restart.read_marker(SID) is None

    def test_a_continuation_nothing_can_carry_drops_the_claim(self):
        """Else every later start would retry it and burn a resume each time."""
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker()
        runner = _Runner(queue_ok=False)

        assert _scan(runner) == 0
        assert len(runner.queued) == 1
        assert goal_restart.read_marker(SID) is None

    def test_without_the_key_the_scan_does_nothing(self):
        _config(self.home)
        _set_goal()
        _plant_marker()
        runner = _Runner()

        assert _scan(runner) == 0
        assert runner.queued == []

    def test_several_sessions_are_each_resumed_once(self):
        _config(self.home, resume_on_start=True)
        for sid in ("s-1", "s-2", "s-3"):
            _set_goal(sid)
            _plant_marker(sid)
        runner = _Runner()

        assert _scan(runner) == 3
        assert sorted(q[0] for q in runner.queued) == ["s-1", "s-2", "s-3"]

    def test_a_runner_without_the_hooks_queues_nothing(self):
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker()

        assert _scan(object()) == 0


# ── the restart limit ────────────────────────────────────────────────


class TestRestartLimit(_HomeCase):
    def test_at_the_limit_the_goal_is_paused_instead(self):
        _config(self.home, resume_on_start=True, max_restart_resumes=2)
        _set_goal()
        _plant_marker(resumes=2)
        runner = _Runner()

        assert _scan(runner) == 0
        assert runner.queued == []
        assert goals.load_goal(SID).status == "paused"
        assert goals.load_goal(SID).paused_reason == goal_restart.RESTART_LIMIT_REASON
        assert goal_restart.read_marker(SID) is None

    def test_below_the_limit_it_is_resumed(self):
        _config(self.home, resume_on_start=True, max_restart_resumes=2)
        _set_goal()
        _plant_marker(resumes=1)
        runner = _Runner()

        assert _scan(runner) == 1
        assert goals.load_goal(SID).status == "active"

    def test_a_restart_loop_stops_after_the_default_limit(self):
        """Three starts in a row resume; the fourth pauses."""
        _config(self.home, resume_on_start=True)
        _set_goal()
        _plant_marker()
        runner = _Runner()

        resumed = 0
        for boot in ("b1", "b2", "b3", "b4"):
            resumed += _scan(runner, boot)
            # The resumed turn died again: the marker stays, but of the boot that wrote it.

        assert resumed == goal_restart.DEFAULT_MAX_RESTART_RESUMES == 3
        assert goals.load_goal(SID).status == "paused"

    def _check_a_garbage_limit_falls_back_to_the_default(self, value):
        _config(self.home, resume_on_start=True, max_restart_resumes=value)

        assert goal_restart.max_restart_resumes() == goal_restart.DEFAULT_MAX_RESTART_RESUMES

    def test_a_garbage_limit_falls_back_to_the_default_0(self):
        self._check_a_garbage_limit_falls_back_to_the_default(0)

    def test_a_garbage_limit_falls_back_to_the_default_1(self):
        self._check_a_garbage_limit_falls_back_to_the_default(-1)

    def test_a_garbage_limit_falls_back_to_the_default_2(self):
        self._check_a_garbage_limit_falls_back_to_the_default("many")


# ── the wiring: marker write, removal and the startup scan ───────────


def _source(src: str) -> str:
    return (ROOT / src).read_text(encoding="utf-8")


class TestWiring(_HomeCase):
    def _check_every_turn_loop_marks_its_start_and_its_end(self, platform, src):
        text = _source(src)
        assert "note_goal_turn_start" in text, platform
        assert "note_goal_turn_end" in text, platform

    def test_every_turn_loop_marks_its_start_and_its_end_0(self):
        self._check_every_turn_loop_marks_its_start_and_its_end(
            "cli", "hermes_cli/cli_tui_runtime_mixin.py")

    def test_every_turn_loop_marks_its_start_and_its_end_1(self):
        self._check_every_turn_loop_marks_its_start_and_its_end(
            "webapp", "tui_gateway/prompt_turn.py")

    def test_every_turn_loop_marks_its_start_and_its_end_2(self):
        self._check_every_turn_loop_marks_its_start_and_its_end(
            "gateway", "gateway/run_inbound.py")

    def test_every_turn_loop_marks_its_start_and_its_end_3(self):
        self._check_every_turn_loop_marks_its_start_and_its_end(
            "api_server", "gateway/platforms/api_server_goals.py")

    def test_the_marker_is_removed_in_a_finally(self):
        """A turn that raises must not leave a marker: only a dead process may."""
        for src in ("hermes_cli/cli_tui_runtime_mixin.py", "tui_gateway/prompt_turn.py",
                    "gateway/run_inbound.py", "gateway/platforms/api_server_goals.py"):
            lines = _source(src).splitlines()
            # The use, not the import line that names the start helper too. A to_thread hop passes
            # the function by reference, so the name alone is the marker of the call site.
            uses = [n for n, line in enumerate(lines)
                    if "note_goal_turn_end" in line and "note_goal_turn_start" not in line]
            assert uses, src
            for n in uses:
                assert any("finally:" in line for line in lines[:n]), f"{src}:{n + 1}"

    def test_the_startup_scan_is_wired_into_the_gateway_start(self):
        text = _source("gateway/run_startup.py")
        assert "_resume_interrupted_goals()" in text
        # After the existing resume path, else a session it owns gets a second turn.
        assert text.index("_schedule_resume_pending_sessions()") < text.index("_resume_interrupted_goals()")

    def test_the_runner_implements_the_contract(self):
        from gateway.run_goals import GatewayGoalsMixin

        from gateway.run import GatewayRunner

        assert callable(getattr(GatewayRunner, "_goal_restart_resume_pending", None))
        for hook in ("_queue_goal_restart_continuation", "_resume_interrupted_goals", "_goal_turn_session_id"):
            assert callable(getattr(GatewayGoalsMixin, hook, None)), hook

    def test_the_api_server_platform_takes_the_inline_route(self):
        """Its adapter cannot push, so the FIFO would have no reader."""
        _config(self.home, resume_on_start=True)
        from gateway.config import Platform
        from gateway.run_goals import GatewayGoalsMixin

        runner = MagicMock()
        runner.session_store.lookup_by_session_id.return_value = MagicMock(session_id=SID)
        runner._run_inline_api_goal_continuation = AsyncMock(return_value=True)

        ok = asyncio.run(GatewayGoalsMixin._queue_goal_restart_continuation(
            runner, SID, Platform.API_SERVER.value, "keep going"))

        assert ok is True
        runner._run_inline_api_goal_continuation.assert_awaited_once_with(SID, "keep going")
        runner._restored_source.assert_not_called()

    def test_a_push_platform_takes_the_fifo_route(self):
        _config(self.home, resume_on_start=True)
        from gateway.config import Platform
        from gateway.run_goals import GatewayGoalsMixin

        runner = MagicMock()
        runner.session_store.lookup_by_session_id.return_value = MagicMock(session_id=SID)
        runner._restored_source.return_value = MagicMock(platform=Platform.TELEGRAM)
        runner._session_key_for_source.return_value = "telegram:1"

        ok = asyncio.run(GatewayGoalsMixin._queue_goal_restart_continuation(
            runner, SID, Platform.TELEGRAM.value, "keep going"))

        assert ok is True
        runner._enqueue_fifo.assert_called_once()

    def test_an_unknown_session_carries_nothing(self):
        _config(self.home, resume_on_start=True)
        from gateway.run_goals import GatewayGoalsMixin

        runner = MagicMock()
        runner.session_store.lookup_by_session_id.return_value = None

        ok = asyncio.run(GatewayGoalsMixin._queue_goal_restart_continuation(
            runner, SID, "telegram", "keep going"))

        assert ok is False

    def test_ownership_follows_the_slot_not_the_flag(self):
        runner = MagicMock()
        runner.session_authority = None
        runner.session_authorities = None
        runner.session_store.lookup_by_session_id.return_value = MagicMock(resume_pending=True)
        runner._is_session_running.return_value = False
        assert goal_restart.session_owned(runner, SID) is False

        runner._is_session_running.return_value = True
        assert goal_restart.session_owned(runner, SID) is True

    def test_a_failed_session_lookup_defers_to_the_existing_owner(self):
        """Unknown must not risk a double turn."""
        runner = MagicMock()
        runner.session_store.lookup_by_session_id.side_effect = RuntimeError("db down")

        assert goal_restart.session_owned(runner, SID) is True

    def test_the_gateway_marker_session_id_is_empty_without_the_key(self):
        _config(self.home)
        from gateway.run_goals import GatewayGoalsMixin

        runner = MagicMock()
        sid = asyncio.run(GatewayGoalsMixin._goal_turn_session_id(runner, None, None))

        assert sid == ""
        runner.session_store.lookup_by_session_key.assert_not_called()

    def test_the_gateway_marker_session_id_comes_from_the_route(self):
        _config(self.home, resume_on_start=True)
        from gateway.run_goals import GatewayGoalsMixin

        runner = MagicMock()
        runner._session_key_for_source.return_value = "telegram:1"
        runner.session_store.lookup_by_session_key.return_value = MagicMock(session_id=SID)

        assert asyncio.run(GatewayGoalsMixin._goal_turn_session_id(runner, None, None)) == SID


# ── the api_server inline loop marks each of its turns ────────────────


class _Adapter:
    def __init__(self, *results):
        self.sessions: list[str] = []
        self.markers: list[object] = []
        self._results = [(r, {}) for r in results]

    async def _run_agent(self, **kw):
        self.sessions.append(kw.get("session_id"))
        # What a process dying right here would leave behind.
        self.markers.append(goal_restart.read_marker(kw.get("session_id")))
        return self._results.pop(0)

    async def _conversation_history_for_session(self, sid):
        return []


def _loop_manager(*, turns: int) -> MagicMock:
    """A manager that keeps the inline loop going for exactly *turns* turns."""
    mgr = MagicMock()
    mgr.is_active.return_value = True
    mgr.has_goal.return_value = True
    # One decision per completed turn; the last one stops the loop.
    mgr.evaluate_after_turn.side_effect = [
        {"should_continue": i < turns - 1, "continuation_prompt": "keep going", "message": ""}
        for i in range(turns)
    ]
    return mgr


class TestApiServerLoopMarker(_HomeCase):
    def test_the_api_server_loop_holds_a_marker_during_each_turn(self):
        _config(self.home, api_server="inline", resume_on_start=True)
        _set_goal()
        from gateway.platforms.api_server_goals import make_goal_run_agent

        adapter = _Adapter({"final_response": "one", "session_id": SID},
                           {"final_response": "two", "session_id": SID})
        run = make_goal_run_agent(adapter)
        assert run is not None

        with patch.object(goals, "GoalManager", return_value=_loop_manager(turns=2)):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert len(adapter.markers) == 2
        for marker in adapter.markers:
            assert marker is not None
            assert marker["platform"] == "api_server"
            assert marker["boot_id"] == goal_restart.boot_id()
        # The finished request leaves nothing behind.
        assert goal_restart.read_marker(SID) is None

    def test_the_api_server_loop_writes_no_marker_without_the_key(self):
        _config(self.home, api_server="inline")
        _set_goal()
        from gateway.platforms.api_server_goals import make_goal_run_agent

        adapter = _Adapter({"final_response": "one", "session_id": SID},
                           {"final_response": "two", "session_id": SID})
        run = make_goal_run_agent(adapter)
        with patch.object(goals, "GoalManager", return_value=_loop_manager(turns=2)):
            asyncio.run(run(user_message=GOAL, conversation_history=[], session_id=SID))

        assert adapter.markers == [None, None]
