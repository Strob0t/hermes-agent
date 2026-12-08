"""goals.judge.verifier_toolsets: ``read`` gives the verifier read tools on a turn that has none."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent.subagent_lifecycle import (
    SubagentLaunchRequest,
    SubagentLifecycleError,
    SubagentLifecycleService,
)

WEBHOOK_PARENT = SimpleNamespace(session_id="parent-hook", enabled_toolsets=["hermes-webhook"])
VERDICT = '{"verdict": "done", "reason": "saw the file"}'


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


def _dispatch(tool_name, args):
    from hermes_cli.plugins import _get_pre_tool_call_directive_details

    return _get_pre_tool_call_directive_details(tool_name, args)


class VerifierToolsetsTest(unittest.TestCase):
    def _config(self, mode):
        judge = {} if mode is None else {"verifier_toolsets": mode}
        cfg = patch("hermes_cli.config.load_config", lambda *a, **k: {"goals": {"judge": judge}})
        cfg.start()
        self.addCleanup(cfg.stop)

    def _real_service(self):
        seen = {}

        def build(**kwargs):
            seen["toolsets"] = kwargs.get("toolsets")
            return _FakeChild()

        def run(_index, _goal, _child, _parent):
            return {"status": "completed", "summary": VERDICT, "api_calls": 1, "duration_seconds": 0.0}

        for target, fake in (("agent.subagents.spawn._build_child_agent", build),
                             ("agent.subagents.spawn._run_single_child", run)):
            patcher = patch(target, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        return SubagentLifecycleService(lambda: WEBHOOK_PARENT), seen

    def test_read_mode_webhook_parent_gets_file_and_terminal_and_verdict(self):
        from hermes_cli.goal_verifier import run_verifier

        self._config("read")
        service, seen = self._real_service()
        result = run_verifier("make file x", "done", service=service, parent_agent=WEBHOOK_PARENT)
        self.assertTrue(result is not None and result[0] == "done")
        self.assertEqual(set(seen["toolsets"]), {"file", "terminal"})

    def test_read_mode_request_carries_the_flag_and_both_toolsets(self):
        from hermes_cli.goal_verifier import run_verifier

        self._config("read")
        service = _CapturingService()
        run_verifier("g", "c", service=service, parent_agent=WEBHOOK_PARENT)
        request = service.requests[0]
        self.assertEqual(set(request.allowed_toolsets), {"file", "terminal"})
        self.assertTrue(request.grant_read_toolsets is True and request.read_only_tools)

    def _check_inherit_mode_webhook_parent_has_no_read_toolsets(self, mode):
        from hermes_cli.goal_verifier import run_verifier

        self._config(mode)
        service = _CapturingService()
        self.assertIsNone(run_verifier("g", "c", service=service, parent_agent=WEBHOOK_PARENT))
        self.assertEqual(service.requests, [])

    def test_inherit_mode_webhook_parent_has_no_read_toolsets_0(self):
        self._check_inherit_mode_webhook_parent_has_no_read_toolsets("inherit")

    def test_inherit_mode_webhook_parent_has_no_read_toolsets_1(self):
        self._check_inherit_mode_webhook_parent_has_no_read_toolsets(None)

    def test_read_mode_child_cannot_write_file_or_patch(self):
        from agent.subagent_lifecycle import _read_only_dispatch
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        with _read_only_dispatch(tuple(sorted(VERIFIER_READ_TOOLS))):
            self.assertEqual(_dispatch("write_file", {"path": "x", "content": "y"}).action, "block")
            self.assertEqual(_dispatch("patch", {"path": "x"}).action, "block")
            self.assertNotEqual(_dispatch("read_file", {"path": "x"}).action, "block")

    def test_read_mode_terminal_mutation_blocked_and_read_allowed(self):
        from agent.subagent_lifecycle import _read_only_dispatch
        from hermes_cli.goal_verifier import VERIFIER_READ_TOOLS

        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "x"
            readable = tmp_path / "r.txt"
            readable.write_text("hello")
            with _read_only_dispatch(tuple(sorted(VERIFIER_READ_TOOLS))):
                self.assertEqual(_dispatch("terminal", {"command": f"touch {target}"}).action, "block")
                self.assertEqual(
                    _dispatch("terminal", {"command": f"echo hi > {target}"}).action, "block")
                self.assertNotEqual(
                    _dispatch("terminal", {"command": f"cat {readable}"}).action, "block")
                self.assertNotEqual(
                    _dispatch("terminal", {"command": "ls /tmp && git log -1"}).action, "block")
            self.assertFalse(target.exists())
            self.assertNotEqual(_dispatch("terminal", {"command": f"touch {target}"}).action, "block")

    def test_normal_launch_still_cannot_broaden_parent_toolsets(self):
        service = SubagentLifecycleService(lambda: WEBHOOK_PARENT)
        with self.assertRaisesRegex(SubagentLifecycleError, "broaden"):
            service.launch(SubagentLaunchRequest(goal="g", allowed_toolsets=("file", "terminal")))
        with self.assertRaisesRegex(SubagentLifecycleError, "only together with read_only_tools"):
            service.launch(SubagentLaunchRequest(
                goal="g", allowed_toolsets=("file",), grant_read_toolsets=True))
        with self.assertRaisesRegex(SubagentLifecycleError, "only file and terminal"):
            service.launch(SubagentLaunchRequest(
                goal="g", allowed_toolsets=("web",), read_only_tools=("terminal",),
                grant_read_toolsets=True))


if __name__ == "__main__":
    unittest.main()
