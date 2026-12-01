"""OpenAI Agents SDK implementation of :class:`BridgeAgentProvider`.

The experiment this exists for: the Claude Agent SDK provider's trace runs
~3.5 minutes wall-clock for a 3-page PBIX, and a large share of that is
runtime overhead rather than model quality — the SDK spawns the Node
``claude`` CLI as a subprocess and round-trips every in-process MCP tool
call through it. This provider runs the *same* agent (same system prompt,
same 16 governed lineage tools from ``tools.py``, same activity events, same
``BridgeTurnResult`` contract) directly over the OpenAI Responses API — no
subprocess, no MCP hop — so a trace's latency difference between the two is
attributable to model + runtime, not to a different agent design.

Toggle with ``BRIDGE_AGENT_PROVIDER=openai`` (see ``provider.py``), model
with ``BRIDGE_OPENAI_MODEL`` (default ``gpt-5.6-terra``) and reasoning with
``BRIDGE_OPENAI_EFFORT`` (default ``low``) — mirroring the main chat agent's
``AGENT_PROVIDER``/``OPENAI_MODEL`` toggles.

Human-in-the-loop resume: the Claude provider resumes a paused trace via the
CLI's own ``resume=<claude_session_id>``. The OpenAI runtime has no CLI
session to resume, so conversation memory lives in an ``SQLiteSession``
keyed by the *bridge* session id (``BRIDGE_OPENAI_SESSION_DB`` overrides the
db file) — ``resume_session_id`` is only used as a "this thread already
exists" marker, and the returned ``claude_session_id`` is a stable
``openai:<session_id>`` tag persisted by the orchestrator like any other.

No Windows event-loop split needed here (see ``claude_provider.py``'s module
docstring for that saga): this provider never spawns a subprocess, and every
tool handler runs on the app's own loop where the DB pools live.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from agents import Agent, FunctionTool, ItemHelpers, MessageOutputItem, ModelSettings, Runner, SQLiteSession
from agents.exceptions import AgentsException, MaxTurnsExceeded
from claude_agent_sdk import SdkMcpTool
from openai.types.shared import Reasoning

from central_reporting_agent.bridge.activity import registry as activity_registry
from central_reporting_agent.bridge.claude_runtime.provider import BridgeTurnResult
from central_reporting_agent.bridge.claude_runtime.system_prompt import BRIDGE_SYSTEM_PROMPT
from central_reporting_agent.bridge.claude_runtime.tools import build_tools

LOGGER = logging.getLogger(__name__)

_DEFAULT_MODEL = "gpt-5.6-terra"
_DEFAULT_MAX_TURNS = 100


def _session_db_path() -> str:
    configured = os.getenv("BRIDGE_OPENAI_SESSION_DB")
    if configured:
        return configured
    return str(Path(tempfile.gettempdir()) / "bridge_openai_sessions.db")


def _tool_output_text(result: dict[str, Any]) -> str:
    """Flatten a ``tools.py`` handler's MCP-shaped result (``{"content":
    [{"type": "text", "text": ...}], "is_error": bool}``) into the plain
    string the Agents SDK expects a tool to return. ``is_error`` results
    stay ordinary text — that's how the MCP path surfaces them to the model
    too (the model reads the message and self-corrects; the turn itself
    never aborts)."""
    parts = [
        str(block.get("text") or "")
        for block in result.get("content") or []
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    return "\n".join(p for p in parts if p) or "(no output)"


_PY_TYPE_TO_JSON = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _normalize_schema(input_schema: dict[str, Any] | None) -> dict[str, Any]:
    """``tools.py`` declares schemas in BOTH styles the Claude SDK accepts:
    full JSON Schema dicts AND the ``{"schema": str, "limit": int}``
    Python-type shorthand (converted internally by ``create_sdk_mcp_server``,
    which this provider doesn't go through). Passing a shorthand schema raw
    to the OpenAI client is exactly the live failure this normalizer exists
    for: ``json.dumps(str)`` → "Object of type type is not JSON serializable"
    and the whole trace turn dies before its first model response."""
    if not input_schema:
        return {"type": "object", "properties": {}}
    if input_schema.get("type") == "object" or "properties" in input_schema:
        return {"type": "object", **input_schema}
    properties = {
        key: {"type": _PY_TYPE_TO_JSON[value]}
        if isinstance(value, type) and value in _PY_TYPE_TO_JSON
        else value
        if isinstance(value, dict)
        else {"type": "string"}
        for key, value in input_schema.items()
    }
    return {"type": "object", "properties": properties}


def _adapt_tool(sdk_tool: SdkMcpTool[Any], *, session_id: str) -> FunctionTool:
    """Wrap one ``tools.py`` SdkMcpTool as an Agents SDK FunctionTool —
    same name, description, JSON schema, and handler; plus the same per-call
    logging and ``tool_call`` activity event the Claude provider emits (the
    BYOP UI's activity feed must not care which provider ran the trace)."""
    real_handler = sdk_tool.handler
    schema = _normalize_schema(sdk_tool.input_schema)

    async def on_invoke(_ctx: Any, args_json: str) -> str:
        args: dict[str, Any] = json.loads(args_json) if args_json else {}
        started = time.monotonic()
        LOGGER.info("bridge[%s] tool call start: %s args=%r", session_id, sdk_tool.name, args)
        await activity_registry.publish(session_id, "tool_call", tool=sdk_tool.name, arguments=args)
        try:
            result = await real_handler(args)
        except Exception:
            elapsed_ms = (time.monotonic() - started) * 1000
            LOGGER.exception("bridge[%s] tool call failed: %s (%.0fms)", session_id, sdk_tool.name, elapsed_ms)
            raise
        elapsed_ms = (time.monotonic() - started) * 1000
        LOGGER.info("bridge[%s] tool call done: %s (%.0fms)", session_id, sdk_tool.name, elapsed_ms)
        return _tool_output_text(result)

    return FunctionTool(
        name=sdk_tool.name,
        description=sdk_tool.description,
        params_json_schema=schema,
        on_invoke_tool=on_invoke,
        # tools.py's schemas are plain JSON Schema (optional params, no
        # additionalProperties:false) — strict mode would reject them.
        strict_json_schema=False,
    )


class OpenAIAgentsBridgeProvider:
    async def run_turn(self, *, session_id: str, prompt: str, resume_session_id: str | None) -> BridgeTurnResult:
        tools = [_adapt_tool(t, session_id=session_id) for t in build_tools(session_id)]
        agent = Agent(
            name="Source Bridge lineage agent",
            instructions=BRIDGE_SYSTEM_PROMPT,
            tools=tools,
            model=os.getenv("BRIDGE_OPENAI_MODEL") or _DEFAULT_MODEL,
            model_settings=ModelSettings(
                reasoning=Reasoning(effort=(os.getenv("BRIDGE_OPENAI_EFFORT") or "low")),  # type: ignore[arg-type]
            ),
        )
        memory = SQLiteSession(f"bridge-{session_id}", _session_db_path())

        turn_started = time.monotonic()
        LOGGER.info(
            "bridge[%s] turn start (openai): resume=%s prompt_chars=%d",
            session_id,
            resume_session_id,
            len(prompt),
        )

        narration_parts: list[str] = []
        error: str | None = None
        try:
            result = await Runner.run(
                agent,
                prompt,
                session=memory,
                max_turns=int(os.getenv("BRIDGE_OPENAI_MAX_TURNS", str(_DEFAULT_MAX_TURNS))),
            )
            # Mirror the Claude provider's narration: every assistant text
            # message from the whole turn, not just the final one — the BYOP
            # UI shows this as the agent's running commentary.
            for item in result.new_items:
                if isinstance(item, MessageOutputItem):
                    text = ItemHelpers.text_message_output(item).strip()
                    if text:
                        narration_parts.append(text)
            if not narration_parts and result.final_output is not None:
                narration_parts.append(str(result.final_output))
        except MaxTurnsExceeded as exc:
            error = f"the agent turn hit max_turns mid-investigation — {exc}"
        except AgentsException as exc:
            error = f"{type(exc).__name__}: {exc}"

        elapsed_ms = (time.monotonic() - turn_started) * 1000
        LOGGER.info("bridge[%s] turn end (openai): wall_ms=%.0f error=%s", session_id, elapsed_ms, bool(error))

        return BridgeTurnResult(
            claude_session_id=f"openai:{session_id}",
            narration="\n\n".join(narration_parts),
            error=error,
        )
