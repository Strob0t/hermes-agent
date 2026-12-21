"""Fork carry of upstream #129864: the plugins.manage settings form reads nested values of dotted keys."""

import pytest

from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest
from tui_gateway import server

MANIFEST = """\
name: nested-fork
version: 1.0.0
config_schema:
  retry.policy: {type: str, choices: [standard, careful], default: standard}
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "hermes-home"
    (home / "plugins" / "nested-fork").mkdir(parents=True)
    (home / "plugins" / "nested-fork" / "plugin.yaml").write_text(MANIFEST, encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


def _rpc(**params):
    return server.handle_request(  # ty: ignore[missing-attribute]
        {"id": "1", "method": "plugins.manage", "params": params})


def _policy(row):
    return next(f["value"] for f in row["settings_schema"] if f["key"] == "retry.policy")


def test_settings_form_shows_saved_nested_dotted_value(home):
    rows = _rpc(action="list")["result"]["plugins"]
    assert _policy(next(r for r in rows if r["key"] == "nested-fork")) == "standard"

    resp = _rpc(action="settings", key="nested-fork", values={"retry.policy": "careful"})
    assert resp["result"]["ok"] is True
    assert _policy(resp["result"]["plugin"]) == "careful"

    rows = _rpc(action="list")["result"]["plugins"]
    assert _policy(next(r for r in rows if r["key"] == "nested-fork")) == "careful"
    assert "retry:\n" in (home / "config.yaml").read_text(encoding="utf-8")
    ctx = PluginContext(PluginManifest(name="nested-fork"), PluginManager())
    assert ctx.get_config("retry.policy") == "careful"
