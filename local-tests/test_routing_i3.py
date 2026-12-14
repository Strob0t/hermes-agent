"""i3: verifier model pin (goals.judge.verifier_provider/_model) and aux slots in sync with defaults."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class _FakeService:
    """Stands in for SubagentLifecycleService: records the launch request, returns a done verdict."""

    def __init__(self):
        self.requests: list = []

    def launch(self, request):
        self.requests.append(request)
        return {"subagent_id": "fake-verifier-i3"}

    def wait(self, handle, *, timeout_seconds=None):
        return SimpleNamespace(completed=True, timed_out=False)

    def result(self, handle):
        return SimpleNamespace(summary=json.dumps({"verdict": "done", "reason": "ok"}))


class VerifierPinCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        self.hermes_home = tmp_path / ".hermes"
        self.hermes_home.mkdir()
        for p in (patch.object(Path, "home", lambda: tmp_path),
                  patch.dict(os.environ, {"HERMES_HOME": str(self.hermes_home)})):
            p.start()
            self.addCleanup(p.stop)

    def _request(self, config_text: str):
        from hermes_cli import goal_verifier

        (self.hermes_home / "config.yaml").write_text(config_text, encoding="utf-8")
        service = _FakeService()
        out = goal_verifier.run_verifier("create /tmp/x", "I created it.", service=service)
        self.assertIsNotNone(out)
        self.assertEqual(out[0], "done")
        self.assertEqual(len(service.requests), 1)
        return service.requests[0]

    def test_both_empty_keeps_delegation_routing(self):
        request = self._request(
            "goals:\n  judge:\n    verifier_provider: ''\n    verifier_model: ''\n"
            "auxiliary:\n  goal_judge:\n    model: judge\n"
        )
        self.assertIsNone(request.provider)
        self.assertFalse(request.model)

    def test_provider_only_uses_goal_judge_model(self):
        request = self._request(
            "goals:\n  judge:\n    verifier_provider: bifrost\n    verifier_model: ''\n"
            "auxiliary:\n  goal_judge:\n    model: judge\n"
        )
        self.assertEqual(request.provider, "bifrost")
        self.assertEqual(request.model, "judge")

    def test_both_set_are_exact(self):
        request = self._request(
            "goals:\n  judge:\n    verifier_provider: bifrost\n    verifier_model: pinned-verifier\n"
            "auxiliary:\n  goal_judge:\n    model: judge\n"
        )
        self.assertEqual(request.provider, "bifrost")
        self.assertEqual(request.model, "pinned-verifier")


class AuxSlotsInSync(unittest.TestCase):
    def test_slots_match_default_auxiliary(self):
        from hermes_cli.config_defaults import DEFAULT_CONFIG
        from hermes_cli.web_server_config import _AUX_TASK_SLOTS

        aux = DEFAULT_CONFIG["auxiliary"]
        for slot in _AUX_TASK_SLOTS:
            self.assertIn(slot, aux)
        tasks = [k for k, v in aux.items() if isinstance(v, dict) and "provider" in v and "model" in v]
        self.assertEqual(set(tasks), set(_AUX_TASK_SLOTS))
        self.assertEqual(len(_AUX_TASK_SLOTS), len(set(_AUX_TASK_SLOTS)))
        self.assertIn("side_question", _AUX_TASK_SLOTS)
        self.assertIn("goal_judge", _AUX_TASK_SLOTS)

    def test_new_judge_keys_default_empty(self):
        from hermes_cli.config_defaults import DEFAULT_CONFIG

        judge = DEFAULT_CONFIG["goals"]["judge"]
        self.assertEqual(judge["verifier_provider"], "")
        self.assertEqual(judge["verifier_model"], "")


if __name__ == "__main__":
    unittest.main()
