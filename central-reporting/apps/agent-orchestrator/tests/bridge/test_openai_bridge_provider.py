"""Tests for the OpenAI Agents SDK bridge provider — the BRIDGE_AGENT_PROVIDER
seam's second implementation. Covers what must hold for a provider swap to be
invisible to the orchestrator and the BYOP UI: factory selection, the
SdkMcpTool→FunctionTool adaptation (schema shape, output flattening, activity
events), and run_turn's BridgeTurnResult contract including error paths.
The real Responses API is never called — Runner.run is stubbed.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from agents.exceptions import MaxTurnsExceeded
from claude_agent_sdk import SdkMcpTool

from central_reporting_agent.bridge.activity import registry as activity_registry
from central_reporting_agent.bridge.claude_runtime import openai_provider
from central_reporting_agent.bridge.claude_runtime.openai_provider import (
    OpenAIAgentsBridgeProvider,
    _adapt_tool,
    _tool_output_text,
)
from central_reporting_agent.bridge.claude_runtime.provider import create_bridge_agent_provider


def test_factory_selects_openai_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIDGE_AGENT_PROVIDER", "openai")
    assert isinstance(create_bridge_agent_provider(), OpenAIAgentsBridgeProvider)


def _sdk_tool(handler, *, name: str = "sample_tool", input_schema: dict | None = None) -> SdkMcpTool[Any]:
    return SdkMcpTool(
        name=name,
        description="a tool",
        input_schema=input_schema if input_schema is not None else {"type": "object", "properties": {}},
        handler=handler,
    )


def test_tool_output_text_flattens_mcp_content_blocks() -> None:
    assert _tool_output_text({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}) == "a\nb"
    assert _tool_output_text({"content": []}) == "(no output)"


def test_adapt_tool_invokes_handler_and_publishes_activity(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_args: list[dict] = []
    published: list[tuple] = []

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        seen_args.append(args)
        return {"content": [{"type": "text", "text": f"hello {args['who']}"}], "is_error": False}

    async def fake_publish(session_id: str, kind: str, **payload: Any) -> None:
        published.append((session_id, kind, payload))

    monkeypatch.setattr(activity_registry, "publish", fake_publish)
    tool = _adapt_tool(_sdk_tool(handler), session_id="sess_t")

    out = asyncio.run(tool.on_invoke_tool(None, json.dumps({"who": "world"})))

    assert out == "hello world"
    assert seen_args == [{"who": "world"}]
    assert published == [("sess_t", "tool_call", {"tool": "sample_tool", "arguments": {"who": "world"}})]
    assert tool.strict_json_schema is False


def test_adapt_tool_fixes_bare_empty_schema() -> None:
    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": "ok"}]}

    # tools.py declares no-arg tools with a bare {} — the Responses API
    # requires an object schema.
    tool = _adapt_tool(_sdk_tool(handler, input_schema={}), session_id="sess_t")
    assert tool.params_json_schema["type"] == "object"


def test_adapt_tool_converts_python_type_shorthand_schemas() -> None:
    """Live failure regression: tools.py declares several schemas in the
    Claude SDK's ``{"schema": str, "limit": int}`` Python-type shorthand.
    Passed through raw, the OpenAI client dies with "Object of type type is
    not JSON serializable" before the first model response — the first real
    gpt-5.6-terra trace failed exactly this way."""

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": "ok"}]}

    tool = _adapt_tool(
        _sdk_tool(handler, input_schema={"schema": str, "limit": int, "flag": bool}), session_id="sess_t"
    )

    json.dumps(tool.params_json_schema)  # must never raise
    assert tool.params_json_schema == {
        "type": "object",
        "properties": {"schema": {"type": "string"}, "limit": {"type": "integer"}, "flag": {"type": "boolean"}},
    }


def test_every_real_bridge_tool_adapts_to_a_serializable_object_schema() -> None:
    """The whole real tool set, not synthetic samples — whatever schema style
    tools.py uses now or later, every adapted schema must be a plain
    JSON-serializable object schema or the Responses API rejects the turn."""
    from central_reporting_agent.bridge.claude_runtime.tools import build_tools

    for sdk_tool in build_tools("sess_schema_check"):
        adapted = _adapt_tool(sdk_tool, session_id="sess_schema_check")
        json.dumps(adapted.params_json_schema)  # must never raise
        assert adapted.params_json_schema["type"] == "object", adapted.name


class _FakeMessageItem:
    """Stands in for MessageOutputItem in run_turn's narration loop."""


def test_run_turn_returns_narration_and_openai_session_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResult:
        new_items: list = []
        final_output = "All fields mapped."

    async def fake_run(agent, prompt, *, session, max_turns):
        assert "lineage" in agent.name.lower()
        assert prompt == "trace this"
        assert max_turns == 100
        return FakeResult()

    monkeypatch.setattr(openai_provider.Runner, "run", fake_run)
    monkeypatch.setattr(openai_provider, "build_tools", lambda session_id: [])

    result = asyncio.run(
        OpenAIAgentsBridgeProvider().run_turn(session_id="sess_x", prompt="trace this", resume_session_id=None)
    )

    assert result.error is None
    assert result.narration == "All fields mapped."
    assert result.claude_session_id == "openai:sess_x"


def test_run_turn_surfaces_max_turns_as_error_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_run(agent, prompt, *, session, max_turns):
        raise MaxTurnsExceeded("Max turns (100) exceeded")

    monkeypatch.setattr(openai_provider.Runner, "run", fake_run)
    monkeypatch.setattr(openai_provider, "build_tools", lambda session_id: [])

    result = asyncio.run(
        OpenAIAgentsBridgeProvider().run_turn(session_id="sess_x", prompt="p", resume_session_id="openai:sess_x")
    )

    assert result.error is not None
    assert "max_turns" in result.error
    assert result.claude_session_id == "openai:sess_x"


def test_run_turn_reuses_the_same_session_key_across_resumes(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """HITL resume contract: the conversation memory is keyed by the BRIDGE
    session id, so a resumed turn (resume_session_id set) and the original
    turn land in the same SQLiteSession thread."""
    monkeypatch.setenv("BRIDGE_OPENAI_SESSION_DB", str(tmp_path / "mem.db"))
    session_ids: list[str] = []

    class FakeResult:
        new_items: list = []
        final_output = "ok"

    async def fake_run(agent, prompt, *, session, max_turns):
        session_ids.append(session.session_id)
        return FakeResult()

    monkeypatch.setattr(openai_provider.Runner, "run", fake_run)
    monkeypatch.setattr(openai_provider, "build_tools", lambda session_id: [])

    provider = OpenAIAgentsBridgeProvider()
    asyncio.run(provider.run_turn(session_id="sess_y", prompt="start", resume_session_id=None))
    asyncio.run(provider.run_turn(session_id="sess_y", prompt="resume", resume_session_id="openai:sess_y"))

    assert session_ids == ["bridge-sess_y", "bridge-sess_y"]
