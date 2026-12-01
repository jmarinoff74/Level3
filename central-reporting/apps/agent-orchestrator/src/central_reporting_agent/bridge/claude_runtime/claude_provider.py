"""Claude Agent SDK implementation of :class:`BridgeAgentProvider`.

Uses ``ClaudeSDKClient`` (not the one-shot ``query()`` helper) because a
lineage-tracing turn can call many tools in a single agentic pass — tool
calls are handled entirely by the SDK's own loop within one
``client.query()`` — and because resuming after a human-in-the-loop pause
needs ``ClaudeAgentOptions(resume=...)``.

Requires the Node-based Claude Code CLI on PATH (``npm install -g
@anthropic-ai/claude-code``) — the Python SDK is a thin async wrapper that
spawns it as a subprocess; ``claude-agent-sdk`` alone is not sufficient.

Authenticates via AWS Bedrock per the product decision for this feature —
set ``CLAUDE_CODE_USE_BEDROCK=1`` and the standard AWS credential chain
(profile/role), not ``ANTHROPIC_API_KEY``. This keeps Source Bridge on the
same AWS/Secrets-Manager-centric credential model as the rest of this
workspace, unlike the OpenAI-key-based main chat agent.

NOTE: this is the first Claude Agent SDK integration in this repository. The
tool-call flow, ``allowed_tools`` naming, and Bedrock env wiring below are
built from the installed SDK's verified API surface and its own bundled
documentation, but have not been exercised end-to-end against a live,
credentialed Claude Code CLI in this environment — validate with a real run
before relying on it in production.

Windows-only event-loop split: the Claude Agent SDK spawns the ``claude`` CLI
via ``asyncio.create_subprocess_exec``, which raises ``NotImplementedError``
under ``SelectorEventLoop`` — the loop this whole app is forced onto on
Windows (``dev_server.py``'s ``_configure_event_loop_policy``, because
psycopg's async pool needs ``add_reader``/``add_writer``, which
``ProactorEventLoop`` doesn't implement on Windows). Neither loop
implementation supports both psycopg and subprocess spawning at once, so on
Windows the whole Claude turn (subprocess I/O *and* the SDK's in-process tool
dispatch) runs on a dedicated thread with its own ``ProactorEventLoop``, and
every tool call / activity-publish that touches the app's shared DB pools is
bridged back to the caller's (Selector) loop via
``asyncio.run_coroutine_threadsafe``. macOS/Linux are unaffected — subprocess
spawning works fine under the default Selector-based loop there, so the turn
just runs directly on the ambient loop.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from typing import Any, Awaitable, Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SdkMcpTool,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
)

from central_reporting_agent.bridge.activity import registry as activity_registry
from central_reporting_agent.bridge.claude_runtime.provider import BridgeTurnResult
from central_reporting_agent.bridge.claude_runtime.system_prompt import BRIDGE_SYSTEM_PROMPT
from central_reporting_agent.bridge.claude_runtime.tools import build_tools

LOGGER = logging.getLogger(__name__)

_ON_WINDOWS = sys.platform == "win32"


def _wrap_tool_for_loop(tool: SdkMcpTool[Any], loop: asyncio.AbstractEventLoop) -> SdkMcpTool[Any]:
    """Rebuild ``tool`` with a handler that runs the real handler on ``loop``
    (the app's main Selector loop) instead of wherever this tool ends up
    being invoked from (the dedicated Proactor loop, on Windows) — every
    handler in ``tools.py`` touches Postgres via ``pg_bridge_connector`` or
    ``central_reporting_core.db``, both of which only work on ``loop``."""
    real_handler = tool.handler

    async def bridged_handler(args: dict[str, Any]) -> dict[str, Any]:
        future = asyncio.run_coroutine_threadsafe(real_handler(args), loop)
        return await asyncio.wrap_future(future)

    return SdkMcpTool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        handler=bridged_handler,
        annotations=tool.annotations,
    )


def _wrap_tool_for_logging(tool: SdkMcpTool[Any], *, session_id: str) -> SdkMcpTool[Any]:
    """Log each tool call's start/duration/outcome — the one piece of "why
    was this slow" visibility the SDK's own ``ResultMessage`` (turn-level
    only) can't give us. Applied to every tool, on every platform, so a slow
    turn is diagnosable from the log alone instead of the DB-timestamp
    archaeology this was added after (see ADR history / PR discussion)."""
    real_handler = tool.handler

    async def logged_handler(args: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        LOGGER.info("bridge[%s] tool call start: %s args=%r", session_id, tool.name, args)
        try:
            result = await real_handler(args)
        except Exception:
            elapsed_ms = (time.monotonic() - started) * 1000
            LOGGER.exception("bridge[%s] tool call failed: %s (%.0fms)", session_id, tool.name, elapsed_ms)
            raise
        elapsed_ms = (time.monotonic() - started) * 1000
        LOGGER.info("bridge[%s] tool call done: %s (%.0fms)", session_id, tool.name, elapsed_ms)
        return result

    return SdkMcpTool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        handler=logged_handler,
        annotations=tool.annotations,
    )


async def _call_on_loop(coro: Awaitable[Any], loop: asyncio.AbstractEventLoop | None) -> Any:
    """Await ``coro`` directly, or — if ``loop`` is given — bridge it to run
    on that loop's thread. ``coro`` must not have been awaited yet."""
    if loop is None:
        return await coro
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, loop))  # type: ignore[arg-type]


def _run_on_dedicated_proactor_loop(coro_factory: Callable[[], Awaitable[Any]]) -> Any:
    """Windows only: run ``coro_factory()`` to completion on a brand-new
    ``ProactorEventLoop`` on the calling (executor) thread, isolated from the
    app's Selector loop. See the module docstring for why this split exists."""
    loop = asyncio.ProactorEventLoop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro_factory())
    finally:
        loop.close()
        asyncio.set_event_loop(None)


_DEFAULT_MAX_TURNS = 100
# Pinned explicitly rather than left unset — an unset `model` lets the
# installed Claude Code CLI fall back to its own default alias resolution,
# which (as installed here) silently downgrades to Sonnet 4 / Opus 4.6 with a
# stderr warning when its preferred Sonnet 4.5/Opus 4.8 aren't available. This
# agent must only ever run on Sonnet 5.
_DEFAULT_MODEL = "claude-sonnet-5"


def _describe_result_error(message: ResultMessage, *, fallback: str | None) -> str:
    """Build a diagnostic message from a failed ``ResultMessage``.

    ``message.result`` is frequently empty for structural failures (e.g. the
    turn hitting ``max_turns`` mid-investigation, or a transient upstream API
    error) — the previous code only ever looked at ``.result``, so those
    cases collapsed into the useless generic fallback string below with no
    way to tell what actually happened. ``subtype``/``stop_reason``/
    ``errors``/``api_error_status`` carry the real reason and cost nothing to
    include when present.
    """
    parts: list[str] = []
    if message.result:
        parts.append(message.result)
    if message.subtype and message.subtype != "success":
        parts.append(f"subtype={message.subtype}")
    if message.stop_reason:
        parts.append(f"stop_reason={message.stop_reason}")
    if message.api_error_status:
        parts.append(f"api_status={message.api_error_status}")
    if message.errors:
        parts.append("; ".join(message.errors))
    if parts:
        return " — ".join(parts)
    return fallback or "the agent turn ended in an error"


class ClaudeSDKBridgeProvider:
    async def run_turn(self, *, session_id: str, prompt: str, resume_session_id: str | None) -> BridgeTurnResult:
        # Captured before any thread hop — this is the app's real Selector
        # loop, the one every DB pool and the activity registry live on.
        main_loop = asyncio.get_running_loop() if _ON_WINDOWS else None

        tools = build_tools(session_id)
        tools = [_wrap_tool_for_logging(t, session_id=session_id) for t in tools]
        if main_loop is not None:
            tools = [_wrap_tool_for_loop(t, main_loop) for t in tools]
        server = create_sdk_mcp_server(name="bridge", tools=tools)
        options = ClaudeAgentOptions(
            system_prompt=BRIDGE_SYSTEM_PROMPT,
            mcp_servers={"bridge": server},
            # `tools` (Claude Code's own built-ins — Bash, Read, Write, Edit,
            # Glob, Grep, WebFetch, WebSearch, Task, ...) is a SEPARATE gate
            # from `allowed_tools` (which only pre-approves calls, it does not
            # restrict what's callable). Leaving `tools` unset defaults to the
            # CLI's full built-in toolset being available — `[]` is what
            # actually confines this agent to the 9 MCP lineage tools below;
            # without it, `permission_mode="bypassPermissions"` would have let
            # Claude run shell commands or edit files on this host with no
            # approval gate at all.
            tools=[],
            allowed_tools=[t.name for t in tools],
            resume=resume_session_id,
            model=(os.getenv("BRIDGE_CLAUDE_MODEL") or _DEFAULT_MODEL),
            max_turns=int(os.getenv("BRIDGE_CLAUDE_MAX_TURNS", str(_DEFAULT_MAX_TURNS))),
            effort=(os.getenv("BRIDGE_CLAUDE_EFFORT") or "low"),  # type: ignore[arg-type]
            # Was `thinking={"type": "adaptive"}`, but that hit "API Error 400:
            # ... a final assistant message must start with a thinking block"
            # mid-turn, right after the first MCP tool call — i.e. within a
            # single turn's own tool_use/tool_result round-trip, not across a
            # resume. Confirmed on the installed claude-agent-sdk 0.2.118 (and
            # PyPI's latest, 0.2.119, doesn't mention a fix in its changelog):
            # it isn't yet round-tripping thinking blocks correctly for
            # in-process SDK-MCP tools + adaptive thinking together. Disabled
            # per the documented workaround; re-enable adaptive thinking once
            # a claude-agent-sdk release calls this out as fixed.
            thinking={"type": "disabled"},
            # The only tools available at all are the 9 in-process MCP lineage
            # tools above (list_schemas/list_tables/search_schema/describe_table/
            # sample_rows/run_readonly_sql/ask_user_question/record_confident_mapping/
            # propose_mapping_candidates) — all governed and safe to auto-approve,
            # so bypassing the permission prompt for *those* is fine.
            permission_mode="bypassPermissions",
            cwd=None,
        )

        async def _do_turn() -> BridgeTurnResult:
            narration_parts: list[str] = []
            claude_session_id = resume_session_id
            error: str | None = None
            turn_started = time.monotonic()
            LOGGER.info(
                "bridge[%s] turn start: resume=%s prompt_chars=%d",
                session_id,
                resume_session_id,
                len(prompt),
            )

            async with ClaudeSDKClient(options=options) as client:
                await client.query(prompt)
                async for message in client.receive_response():
                    if isinstance(message, AssistantMessage):
                        if message.session_id:
                            claude_session_id = message.session_id
                        if message.error:
                            error = message.error
                        for block in message.content:
                            if isinstance(block, TextBlock) and block.text.strip():
                                narration_parts.append(block.text.strip())
                            elif isinstance(block, ToolUseBlock):
                                await _call_on_loop(
                                    activity_registry.publish(
                                        session_id, "tool_call", tool=block.name, arguments=block.input
                                    ),
                                    main_loop,
                                )
                    elif isinstance(message, ResultMessage):
                        claude_session_id = message.session_id or claude_session_id
                        if message.is_error:
                            error = _describe_result_error(message, fallback=error)
                        # duration_ms is the SDK's own wall-clock measurement for the
                        # whole turn; duration_api_ms is just the upstream API time
                        # within it — the gap between them is subprocess/tool-side
                        # overhead, not API latency. Logged unconditionally (not
                        # just on error) so a *slow-but-successful* turn is still
                        # diagnosable without DB-timestamp archaeology.
                        LOGGER.info(
                            "bridge[%s] turn result: subtype=%s is_error=%s num_turns=%d "
                            "duration_ms=%d duration_api_ms=%d cost_usd=%s",
                            session_id,
                            message.subtype,
                            message.is_error,
                            message.num_turns,
                            message.duration_ms,
                            message.duration_api_ms,
                            message.total_cost_usd,
                        )

            elapsed_ms = (time.monotonic() - turn_started) * 1000
            LOGGER.info("bridge[%s] turn end: wall_ms=%.0f error=%s", session_id, elapsed_ms, bool(error))

            return BridgeTurnResult(
                claude_session_id=claude_session_id,
                narration="\n\n".join(narration_parts),
                error=error,
            )

        if main_loop is not None:
            return await asyncio.to_thread(_run_on_dedicated_proactor_loop, _do_turn)
        return await _do_turn()
