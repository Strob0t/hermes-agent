"""A drain marker present at gateway startup is honored before startup restore (finding 5f37a6147f1b)."""
import os
import tempfile
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture(autouse=True)
def _restore_environ():
    """Importing the gateway or TUI server bridges config into ``os.environ``; later tests must not see it."""
    saved, tempdir = dict(os.environ), tempfile.tempdir
    yield
    os.environ.clear()
    os.environ.update(saved)
    tempfile.tempdir = tempdir


@pytest.mark.asyncio
async def test_marker_present_at_startup_gates_restore_and_first_published_state(tmp_path, monkeypatch):
    import gateway.drain_control as dc
    from gateway.config import GatewayConfig
    from gateway.run import GatewayRunner

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    dc.write_drain_request()
    runner = GatewayRunner(GatewayConfig(sessions_dir=tmp_path / "sessions"))
    monkeypatch.setattr(runner, "_start_secondary_profile_adapters", AsyncMock(return_value=0))
    monkeypatch.setattr(runner, "_start_spawn_background_watchers", MagicMock())
    statuses = []
    monkeypatch.setattr(runner, "_update_runtime_status", lambda state, *a, **k: statuses.append(state))
    at_restore = []

    async def finish_wiring(_count):
        at_restore.append((runner._external_drain_active, list(statuses)))

    monkeypatch.setattr(runner, "_start_finish_wiring", finish_wiring)
    assert await runner.start() is True
    assert at_restore == [(True, ["draining"])]
