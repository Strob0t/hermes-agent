from tools.registry import discover_builtin_tools, registry


def test_discovery_registers_goal_and_session_summary_tools():
    discover_builtin_tools()
    names = set(registry.get_all_tool_names())
    assert "goal_claim" in names
    assert "session_summary" in names
