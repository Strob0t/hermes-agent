"""Readers of the ``goals.*`` and ``auxiliary.goal_judge.*`` config keys.

Every reader resolves one key and falls back to its default when the stored value is garbage.
"""

from __future__ import annotations

from session_rules.automation import DEFAULT_MAX_TURNS

DEFAULT_JUDGE_TIMEOUT = 30.0
# Judge output budget. Reasoning models burn hidden-reasoning tokens before the visible one-line
# JSON verdict; 200 (the original) reliably truncated it and tripped the auto-pause. 4096 covers
# every model live-tested; override via auxiliary.goal_judge.max_tokens.
DEFAULT_JUDGE_MAX_TOKENS = 4096

_GARBAGE = (ValueError, TypeError, AttributeError)


def _as_bool(value) -> bool:
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def _goal_judge_setting(key: str, default, cast):
    """Resolve ``auxiliary.goal_judge.<key>``; non-positive/garbage falls back to ``default``
    rather than crashing the loop. ``load_config()`` is cached on (mtime, size) so this is cheap."""
    from hermes_cli.config import load_config

    try:
        value = cast((load_config().get("auxiliary") or {}).get("goal_judge", {}).get(key, default))
    except _GARBAGE:
        return default
    return value if value > 0 else default


def _goal_setting(group: str, key: str, default, cast):
    """Resolve ``goals.<group>.<key>``; garbage falls back to ``default``."""
    from hermes_cli.config import load_config

    try:
        section = (load_config().get("goals") or {}).get(group) or {}
        return cast(section.get(key, default))
    except _GARBAGE:
        return default


def _goals_option(key: str, default, cast):
    """Resolve a top-level ``goals.<key>``; garbage falls back to ``default``."""
    from hermes_cli.config import load_config

    try:
        return cast((load_config().get("goals") or {}).get(key, default))
    except _GARBAGE:
        return default


def multi_enabled() -> bool:
    """``goals.multi``: several goal items under one session goal, each with its own check."""
    return _goals_option("multi", False, _as_bool)


def agent_tools_enabled() -> bool:
    """``goals.agent_tools``: the model-facing goal tools (goal_set, goal_status, ...)."""
    return _goals_option("agent_tools", False, _as_bool)


def owner_gate_enabled() -> bool:
    """``goals.owner_gate``: a new goal waits for an owner message with "go", and every other
    owner message pauses the running loop."""
    return _goals_option("owner_gate", False, _as_bool)


def goal_max_turns() -> int:
    """``goals.max_turns``: the one source of the /goal turn budget; garbage or 0 gives the default."""
    return _goals_option("max_turns", DEFAULT_MAX_TURNS, int) or DEFAULT_MAX_TURNS


def _goal_limit(key: str) -> int:
    """``goals.limits.<key>`` as a non-negative int; 0 (the default) turns the limit off."""
    value = _goal_setting("limits", key, 0, int)
    return max(0, value)


def _goal_judge_error_config() -> tuple[str, int]:
    """Resolve ``goals.judge.on_error`` and ``goals.judge.max_errors``; garbage falls back to defaults."""
    from hermes_cli.config import load_config

    try:
        judge = (load_config().get("goals") or {}).get("judge") or {}
        on_error = str(judge.get("on_error", "continue")).strip().lower()
        max_errors = int(judge.get("max_errors", 3))
    except _GARBAGE:
        return "continue", 3
    if on_error not in ("continue", "pause") or max_errors <= 0:
        return "continue", 3
    return on_error, max_errors


def _goal_judge_max_tokens() -> int:
    return _goal_judge_setting("max_tokens", DEFAULT_JUDGE_MAX_TOKENS, int)


def _goal_judge_timeout() -> float:
    return _goal_judge_setting("timeout", DEFAULT_JUDGE_TIMEOUT, float)
