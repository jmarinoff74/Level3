"""Tests for the Source Bridge agent-provider seam and its tool set."""

from __future__ import annotations

import pytest
from claude_agent_sdk import ResultMessage

from central_reporting_agent.bridge.claude_runtime.claude_provider import _describe_result_error
from central_reporting_agent.bridge.claude_runtime.provider import create_bridge_agent_provider
from central_reporting_agent.bridge.claude_runtime.tools import build_tools


def _result_message(**overrides: object) -> ResultMessage:
    fields: dict[str, object] = {
        "subtype": "success",
        "duration_ms": 1,
        "duration_api_ms": 1,
        "is_error": True,
        "num_turns": 1,
        "session_id": "sess",
    }
    fields.update(overrides)
    return ResultMessage(**fields)  # type: ignore[arg-type]


def test_describe_result_error_prefers_result_text() -> None:
    message = _result_message(result="the model refused the request")

    assert _describe_result_error(message, fallback=None) == "the model refused the request"


def test_describe_result_error_surfaces_subtype_when_result_is_empty() -> None:
    """This is the exact case the previous code collapsed into the generic
    "the agent turn ended in an error" fallback with no diagnostic value —
    e.g. a turn that stopped because it hit max_turns mid-investigation."""
    message = _result_message(result=None, subtype="error_max_turns")

    described = _describe_result_error(message, fallback=None)
    assert "error_max_turns" in described


def test_describe_result_error_includes_api_status_and_stop_reason() -> None:
    message = _result_message(result=None, subtype="error", stop_reason="max_tokens", api_error_status=529)

    described = _describe_result_error(message, fallback=None)
    assert "529" in described
    assert "max_tokens" in described


def test_describe_result_error_includes_errors_list() -> None:
    message = _result_message(result=None, subtype="error", errors=["tool call failed: connection refused"])

    described = _describe_result_error(message, fallback=None)
    assert "connection refused" in described


def test_describe_result_error_falls_back_when_nothing_else_available() -> None:
    message = _result_message(result=None, subtype="success")

    assert _describe_result_error(message, fallback=None) == "the agent turn ended in an error"
    assert _describe_result_error(message, fallback="prior assistant-level error") == "prior assistant-level error"


def test_default_provider_is_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BRIDGE_AGENT_PROVIDER", raising=False)

    provider = create_bridge_agent_provider()

    assert type(provider).__name__ == "OpenAIAgentsBridgeProvider"


def test_claude_provider_is_selectable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIDGE_AGENT_PROVIDER", "claude")

    provider = create_bridge_agent_provider()

    assert type(provider).__name__ == "ClaudeSDKBridgeProvider"


def test_unsupported_provider_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIDGE_AGENT_PROVIDER", "codex")

    with pytest.raises(RuntimeError, match="Unsupported BRIDGE_AGENT_PROVIDER"):
        create_bridge_agent_provider()


def test_build_tools_returns_the_expected_tool_names() -> None:
    tools = build_tools("sess_test")

    names = {t.name for t in tools}
    assert names == {
        "list_schemas",
        "list_tables",
        "search_schema",
        "describe_table",
        "sample_rows",
        "run_readonly_sql",
        "ask_user_question",
        "record_confident_mapping",
        "propose_mapping_candidates",
        "propose_measure_sql",
        "confirm_measure_sql",
        "confirm_column_binding",
        "confirm_lookup_binding",
        "decline_measure",
        "list_context_docs",
        "read_context_doc",
    }


def test_build_tools_produces_fresh_closures_per_session() -> None:
    first = build_tools("sess_a")
    second = build_tools("sess_b")

    assert first[0] is not second[0]
