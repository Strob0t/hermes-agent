"""Judge response window: both values keep head and tail; head_tail keeps the fork's cut marker."""
import os
import tempfile

from hermes_cli.goals import manager as goals


HEAD_MARKER = "HEAD_ONLY_MARKER"
MID_MARKER = "MIDDLE_ONLY_MARKER"
TAIL_MARKER = "TAIL_ONLY_MARKER"


def _long_response() -> str:
    text = ["x"] * 6000
    text[100:100 + len(HEAD_MARKER)] = list(HEAD_MARKER)
    text[3000:3000 + len(MID_MARKER)] = list(MID_MARKER)
    text[5900:5900 + len(TAIL_MARKER)] = list(TAIL_MARKER)
    return "".join(text)


def _window():
    window = getattr(goals, "_judge_response_window", None)
    assert window is not None
    return window


def _head_tail_response() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["HERMES_HOME"] = tmp
        config_path = os.path.join(tmp, "config.yaml")
        with open(config_path, "w", encoding="utf-8") as handle:
            handle.write("goals:\n  judge:\n    response_window: head_tail\n")
        from hermes_cli.config import load_config
        config = load_config()
        assert config["goals"]["judge"]["response_window"] == "head_tail"
        return _window()(_long_response())


def test_default_head_keeps_head_and_tail():
    text = _long_response()
    result = _window()(text)
    assert HEAD_MARKER in result
    assert TAIL_MARKER in result
    assert MID_MARKER not in result
    assert result == text[:2000] + "\n[… omitted …]\n" + text[-2000:]


def test_head_tail_keeps_both_markers():
    text = _long_response()
    result = _head_tail_response()
    assert HEAD_MARKER in result
    assert TAIL_MARKER in result
    assert result == text[:2000] + "\n…[middle truncated]…\n" + text[-2000:]


def test_short_text_unchanged():
    short = "A" * 100
    assert _window()(short) == short
