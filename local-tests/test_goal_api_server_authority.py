"""P4/D6: the verifier judge gets the canonical turn agent on the api_server authority path.

With a session authority, ``APIServerAdapter._run_agent`` hands the turn to ``run_api_turn``: the
turn is admitted and runs as the canonical gateway turn, and the request only observes it. Nothing
fills the request's ``agent_ref`` there (it must stay empty — a disconnect interrupts through it,
while the canonical turn deliberately outlives the request), so the inline goal loop handed
``parent_agent=None`` to the verifier judge and it fell back to the LLM judge on every turn.

The fix is the request-owned observer key ``turn_agent_ref``: ``wire_api_observers`` fills it with
the canonical turn's agent, and the inline runner passes it ONLY in ``goals.judge.mode: verifier``,
so the default judge path passes no new kwarg at all.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from hermes_cli import goals

SID = "api-authority-goal"
LONG_GOAL = (
    "Create the file result.txt whose first line is the sum of the integers in numbers.txt. "
    "Work rule: in each turn do exactly one step, then end the turn with one short status line. "
    "Check: read result.txt back and compare the first line with the sum you computed yourself."
)


class HomeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="api-authority-goal-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = patch.dict(os.environ, {"HERMES_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        goals._DB_CACHE.clear()
        self.addCleanup(goals._DB_CACHE.clear)


def _config(home, judge_mode):
    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as fh:
        fh.write(f"goals:\n  api_server: inline\n  judge:\n    mode: {judge_mode}\n")


# --- (a) wire_api_observers fills turn_agent_ref, agent_ref stays untouched -------------------

class _FakeAuthority:
    """The parts of an authority ``wire_api_observers`` and ``observe_api_turn`` read."""

    def __init__(self, admission_id="adm-1"):
        self.sessions = {SID: SimpleNamespace(event_stream=SimpleNamespace(
            lock=threading.RLock(), execution={"admission_id": admission_id}))}
        self.api_observers = {}
        self.waiters = {}
        self.generations = 7

    def check_approval_generation(self, session_id, generation):
        assert generation == self.generations


def _agent():
    return SimpleNamespace(status_callback=None, interim_assistant_callback=None,
                           tool_progress_callback=None, tool_start_callback=None,
                           tool_complete_callback=None, reasoning_callback=None)


class ObserverWiringTests(HomeCase):
    def test_wire_api_observers_fills_the_turn_agent_ref(self):
        from gateway.session_api_turn import wire_api_observers

        authority = _FakeAuthority()
        turn_agent_ref, agent_ref = [None], [None]
        authority.api_observers["adm-1"] = [{"turn_agent_ref": turn_agent_ref, "agent_ref": agent_ref}]
        agent = _agent()

        wire_api_observers(agent, (authority, SID, authority.generations), False)

        self.assertIs(turn_agent_ref[0], agent)
        # The interrupt handle of the request is NOT this path's business: a disconnect must not be able
        # to stop the shielded canonical turn through it.
        self.assertIsNone(agent_ref[0])

    def test_wire_api_observers_tolerates_an_observer_without_the_key(self):
        """Every other API observer (SSE, runs, progress-only) registers no ``turn_agent_ref``."""
        from gateway.session_api_turn import wire_api_observers

        authority = _FakeAuthority()
        turn_agent_ref = [None]
        authority.api_observers["adm-1"] = [{"stream_delta_callback": lambda text: None},
                                            {"turn_agent_ref": turn_agent_ref}]
        agent = _agent()

        wire_api_observers(agent, (authority, SID, authority.generations), False)

        self.assertIs(turn_agent_ref[0], agent)

    def test_observe_api_turn_registers_the_turn_agent_ref(self):
        """The key survives the observer registration, the hand-off ``wire_api_observers`` reads."""
        from gateway import session_api_turn

        authority = _FakeAuthority()
        authority.persistence = SimpleNamespace(admissions=SimpleNamespace(
            get=lambda admission_id: SimpleNamespace(status="queued")))
        row = {"admission_id": "adm-1", "status": "queued"}
        ref = SimpleNamespace(session_id=SID)
        turn_agent_ref, agent_ref = [None], [None]
        registered = []

        authority._publish_pending = lambda _ref: None

        def _schedule(_ref):
            registered.extend(authority.api_observers["adm-1"])
            authority.waiters["adm-1"].set_result(None)

        authority._schedule = _schedule

        async def _observe():
            with patch.object(session_api_turn, "_settled_api_result", lambda *a: ({}, {})):
                return await session_api_turn.observe_api_turn(
                    (authority, ref, row), turn_agent_ref=turn_agent_ref, agent_ref=agent_ref)

        asyncio.run(_observe())

        self.assertEqual(len(registered), 1)
        self.assertIs(registered[0]["turn_agent_ref"], turn_agent_ref)
        # Only ``turn_agent_ref`` is observer state; the interrupt handle is never registered.
        self.assertNotIn("agent_ref", registered[0])


# --- (b)/(c) the inline runner ----------------------------------------------------------------

class _AuthorityAdapter:
    """A ``_run_agent`` like the authority path: it fills ``turn_agent_ref``, never ``agent_ref``."""

    def __init__(self, *texts, turn_agent=None):
        self.calls = []
        self.turn_agent = turn_agent
        self._results = [(dict(final_response=t, messages=[], session_id=SID), {}) for t in texts]

    async def _run_agent(self, **kw):
        self.calls.append(kw)
        ref = kw.get("turn_agent_ref")
        if isinstance(ref, list) and ref and self.turn_agent is not None:
            ref[0] = self.turn_agent
        return self._results.pop(0)

    async def _conversation_history_for_session(self, sid):
        return []


def _make(adapter):
    from gateway.platforms.api_server_goals import make_goal_run_agent

    return make_goal_run_agent(adapter)


def _capture_parents(seen, verdicts):
    def _evaluate(self, final, *, parent_agent=None, **kw):
        seen.append(parent_agent)
        verdict = verdicts[len(seen) - 1]
        return {"status": "active" if verdict == "continue" else "done",
                "should_continue": verdict == "continue",
                "continuation_prompt": "keep going" if verdict == "continue" else None,
                "verdict": verdict, "reason": "r", "message": "m"}

    return _evaluate


class InlineRunnerTests(HomeCase):
    def test_verifier_mode_hands_the_canonical_turn_agent_to_the_judge(self):
        _config(self.home, "verifier")
        sentinel = object()
        adapter = _AuthorityAdapter("step one done", "report written", turn_agent=sentinel)
        run = _make(adapter)
        self.assertIsNotNone(run)
        seen: list = []

        with patch.object(goals.GoalManager, "evaluate_after_turn",
                          _capture_parents(seen, ["continue", "done"])):
            asyncio.run(run(user_message="/goal " + LONG_GOAL, conversation_history=[], session_id=SID))

        self.assertEqual(len(adapter.calls), 2)
        first = adapter.calls[0]["turn_agent_ref"]
        self.assertTrue(isinstance(first, list) and first[0] is sentinel)
        # One list for the whole loop: every turn's agent lands in the ref the judge then reads.
        self.assertIs(adapter.calls[1]["turn_agent_ref"], first)
        self.assertEqual(seen, [sentinel, sentinel])
        # The request's own interrupt handle stays empty — the authority path never fills it.
        self.assertEqual(adapter.calls[0]["agent_ref"], [None])

    def test_verifier_mode_falls_back_to_the_agent_ref(self):
        """The direct (non-authority) path fills both refs; an unfilled ``turn_agent_ref`` must not
        shadow the agent the streaming door published."""
        _config(self.home, "verifier")
        sentinel = object()

        class DirectAdapter(_AuthorityAdapter):
            async def _run_agent(self, **kw):
                kw["agent_ref"][0] = sentinel
                return await super()._run_agent(**kw)

        adapter = DirectAdapter("step one done", "report written")
        run = _make(adapter)
        seen: list = []

        with patch.object(goals.GoalManager, "evaluate_after_turn",
                          _capture_parents(seen, ["continue", "done"])):
            asyncio.run(run(user_message="/goal " + LONG_GOAL, conversation_history=[], session_id=SID))

        self.assertEqual(seen, [sentinel, sentinel])

    def test_llm_judge_mode_passes_no_turn_agent_ref(self):
        """The default judge path is unchanged: no new kwarg reaches ``_run_agent``."""
        _config(self.home, "llm")
        adapter = _AuthorityAdapter("step one done", "report written")
        run = _make(adapter)
        self.assertIsNotNone(run)

        verdicts = [("continue", "not yet", False, None, False), ("done", "ok", False, None, False)]
        with patch.object(goals, "judge_goal", side_effect=verdicts):
            asyncio.run(run(user_message="/goal " + LONG_GOAL, conversation_history=[], session_id=SID))

        self.assertEqual(len(adapter.calls), 2)
        self.assertTrue(all("turn_agent_ref" not in call for call in adapter.calls))


# --- the adapter kwarg on both paths ----------------------------------------------------------

class AdapterKwargTests(HomeCase):
    def test_run_agent_forwards_the_turn_agent_ref_on_the_authority_path(self):
        """``_run_agent`` passes the ref to ``run_api_turn``, and only when the caller gave one."""
        try:
            import aiohttp  # noqa: F401
        except ImportError:
            self.skipTest("could not import 'aiohttp'")
        from gateway.config import PlatformConfig
        from gateway.platforms.api_server import APIServerAdapter

        captured: list = []

        async def fake_run_api_turn(adapter, **kwargs):
            captured.append(kwargs)
            return {"final_response": "ok"}, {}

        api = APIServerAdapter(PlatformConfig(enabled=True))
        api.gateway_runner = SimpleNamespace(session_authority=object())
        try:
            turn_agent_ref = [None]
            with patch("gateway.session_api_turn.run_api_turn", fake_run_api_turn):
                asyncio.run(api._run_agent(user_message="hi", conversation_history=[], session_id=SID,
                                           turn_agent_ref=turn_agent_ref))
                asyncio.run(api._run_agent(user_message="hi", conversation_history=[], session_id=SID))
        finally:
            api._response_store.close()
            api._run_idempotency_store.close()

        self.assertIs(captured[0]["turn_agent_ref"], turn_agent_ref)
        self.assertNotIn("turn_agent_ref", captured[1])
