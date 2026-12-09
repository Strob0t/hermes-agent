"""display.widget_intent_max_chars: default 4000, a config.yaml value wins."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from hermes_cli.config import load_config


def _loaded_display(yaml_text: str | None) -> dict:
    with tempfile.TemporaryDirectory(dir="/tmp") as home, patch.dict(os.environ, {"HERMES_HOME": home}):
        if yaml_text is not None:
            Path(home, "config.yaml").write_text(yaml_text, encoding="utf-8")
        return load_config().get("display") or {}


def test_default_is_4000():
    assert _loaded_display(None)["widget_intent_max_chars"] == 4000


def test_config_yaml_value_wins():
    assert _loaded_display("display:\n  widget_intent_max_chars: 1200\n")["widget_intent_max_chars"] == 1200
