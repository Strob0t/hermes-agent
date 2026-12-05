"""Tests of the cron fix for agent-reported timeouts (finding 9b3bb1bb815b), run in the image build.

When the agent ends a run with ``failed=True``, its retry loop has swallowed the transport exception
and only returns a summary text. The patch raises ``AgentReportedFailure`` (a ``RuntimeError``) from
``cron.scheduler._final_response_from_result`` with the result's ``failure_reason``, and
``cron.unreachable_retry.is_model_unreachable_failure`` treats ``failure_reason == "timeout"`` as
unreachable, so the bounded re-run ladder applies. The tests show:
 - a failed result with failure_reason "timeout" raises AgentReportedFailure and is unreachable;
 - a failed result with a different failure_reason is not unreachable;
 - the chat delivery summary strips the "AgentReportedFailure:" class-name prefix;
 - a successful result is returned unchanged.
"""
import os
import shutil
import tempfile
import unittest

from cron import scheduler
from cron.unreachable_retry import AgentReportedFailure, is_model_unreachable_failure


class _NoCallAgent:
    session_api_calls = 0


class _AIAgentStub:
    """AIAgent class stand-in; the failure and success paths here do not use it."""


class CronAgentReportedTimeoutTest(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.mkdtemp(prefix="hermes-home-")
        self._old_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = self._home

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self._old_home
        shutil.rmtree(self._home, ignore_errors=True)

    def _raise_for(self, result):
        with self.assertRaises(AgentReportedFailure) as ctx:
            scheduler._final_response_from_result(result, "job1", "Job One", _AIAgentStub)
        return ctx.exception

    def test_timeout_failure_reason_is_unreachable(self):
        exc = self._raise_for({"failed": True, "completed": False, "failure_reason": "timeout",
                               "final_response": "API call failed after 3 retries."})
        self.assertIsInstance(exc, RuntimeError)
        self.assertEqual(exc.failure_reason, "timeout")
        self.assertEqual(str(exc), "API call failed after 3 retries.")
        self.assertTrue(is_model_unreachable_failure(exc, _NoCallAgent()))
        self.assertTrue(is_model_unreachable_failure(exc, None))

    def test_timeout_after_a_model_call_is_not_unreachable(self):
        exc = AgentReportedFailure("x", failure_reason="timeout")
        agent = _NoCallAgent()
        agent.session_api_calls = 2
        self.assertFalse(is_model_unreachable_failure(exc, agent))

    def test_other_failure_reason_is_not_unreachable(self):
        exc = self._raise_for({"failed": True, "failure_reason": "content_policy_blocked",
                               "error": "the request was refused"})
        self.assertEqual(exc.failure_reason, "content_policy_blocked")
        self.assertFalse(is_model_unreachable_failure(exc, _NoCallAgent()))

    def test_missing_failure_reason_is_none(self):
        exc = self._raise_for({"failed": True})
        self.assertIsNone(exc.failure_reason)
        self.assertEqual(str(exc), "agent reported failure")

    def test_delivery_summary_strips_class_prefix(self):
        text = scheduler._summarize_cron_failure_for_delivery(
            {"id": "job1", "name": "Job One"}, "AgentReportedFailure: the widget step stopped early")
        self.assertIn("the widget step stopped early", text)
        self.assertNotIn("AgentReportedFailure", text)

    def test_successful_result_is_unchanged(self):
        out = scheduler._final_response_from_result(
            {"completed": True, "final_response": "All good."}, "job1", "Job One", _AIAgentStub)
        self.assertEqual(out, "All good.")


if __name__ == "__main__":
    unittest.main()
