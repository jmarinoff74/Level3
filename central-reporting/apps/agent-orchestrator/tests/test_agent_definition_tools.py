"""The Dashboard-mode client-tool bridge: a tool the system prompt advertises
but that isn't in build_agent()'s tools list is invisible to the model, even
though its browser-side handler (frontend/lib/agent-tools.ts) works fine —
exactly what happened to update_widget before this file existed."""

from __future__ import annotations

import inspect

from central_reporting_agent import agent_definition


def test_update_widget_is_a_function_tool_with_the_client_tools_schema() -> None:
    tool = agent_definition.update_widget
    assert tool.name == "update_widget"
    schema = tool.params_json_schema
    assert schema.get("required") == ["patch"]
    assert set(schema.get("properties", {})) == {"id", "title", "kind", "selected", "patch"}


def test_update_widget_is_registered_in_build_agent() -> None:
    source = inspect.getsource(agent_definition.build_agent)
    assert "update_widget," in source or "update_widget\n" in source


def test_run_stops_at_browser_tools_whose_result_the_model_reads() -> None:
    # Their proxies return a placeholder; continuing the run would answer from it.
    assert set(agent_definition.CLIENT_READ_TOOLS) == {
        "inspect_workspace", "inspect_canvas", "inspect_dashboard", "discover_metrics", "edit_canvas_widgets"
    }
    for name in agent_definition.CLIENT_READ_TOOLS:
        assert f'ClientToolCall(\n        name="{name}"' in inspect.getsource(agent_definition) or (
            f'ClientToolCall(name="{name}"' in inspect.getsource(agent_definition)
        )
    source = inspect.getsource(agent_definition.build_agent)
    assert "tool_use_behavior=StopAtTools(stop_at_tool_names=list(CLIENT_READ_TOOLS))" in source


def test_spaces_widget_tool_is_registered_with_explicit_target_and_operations() -> None:
    tool = agent_definition.edit_canvas_widgets
    assert tool.name == "edit_canvas_widgets"
    assert set(tool.params_json_schema["required"]) == {"canvas_id", "operations"}
    assert "edit_canvas_widgets," in inspect.getsource(agent_definition.build_agent)
