"""Domain MCP tools, called in-process instead of over loopback HTTP.

A domain that ships its FastMCP server inside this deployment declares
``McpEndpoint.server_ref`` (``module.path:attribute``). The orchestrator then
imports that server object and (a) exposes every tool it registers to the agent
as an Agents-SDK ``FunctionTool``, and (b) dispatches REST-side tool calls
straight to it. One interpreter, one connection pool, no HTTP hop.

Resolution failures raise: a domain that declares a tool surface and silently
gets none is far worse than a loud boot failure.
"""

from __future__ import annotations

import importlib
import json
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from agents import FunctionTool, function_tool

from central_reporting_agent.framework import registry
from central_reporting_agent.framework.domain import DataDomain

LOGGER = logging.getLogger(__name__)

_SERVERS: dict[str, Any] = {}


class DomainUnavailableError(RuntimeError):
    """The domain is not installed, disabled, or ships no in-process server —
    callers turn this into a clean 503 rather than an unhandled failure."""


def _import_server(ref: str) -> Any:
    module_path, separator, attribute = ref.partition(":")
    if not separator or not attribute:
        raise RuntimeError(f"MCP server_ref {ref!r} must be 'module.path:attribute'")
    module = importlib.import_module(module_path)
    try:
        return getattr(module, attribute)
    except AttributeError as error:
        raise RuntimeError(f"MCP server_ref {ref!r} does not name an attribute of {module_path}") from error


def servers() -> list[tuple[DataDomain, Any]]:
    """Installed domains whose MCP server runs in this process, in domain order."""
    resolved: list[tuple[DataDomain, Any]] = []
    for domain in registry.domains():
        ref = domain.mcp.server_ref if domain.mcp else ""
        if not ref:
            continue
        if ref not in _SERVERS:
            _SERVERS[ref] = _import_server(ref)
        resolved.append((domain, _SERVERS[ref]))
    return resolved


def server_for(domain_id: str) -> Any | None:
    return next((server for domain, server in servers() if domain.id == domain_id), None)


async def domain_tools() -> list[FunctionTool]:
    """Every in-process domain tool as an Agents-SDK tool.

    ``strict_mode=False`` on purpose: strict schemas drop parameter defaults and
    mark every field required, which is not what the MCP surface advertises.
    """
    tools: list[FunctionTool] = []
    for domain, server in servers():
        for listed in await server.list_tools():
            name = getattr(listed, "name", None)
            if not name:
                raise RuntimeError(f"Domain {domain.id!r} listed an MCP tool with no name")
            tool = await server.get_tool(name)
            handler = getattr(tool, "fn", None)
            if not callable(handler):
                raise RuntimeError(f"Domain {domain.id!r} tool {name!r} has no callable implementation")
            tools.append(
                function_tool(
                    handler,
                    name_override=name,
                    description_override=tool.description or "",
                    strict_mode=False,
                )
            )
    LOGGER.info("registered %d in-process domain MCP tool(s)", len(tools))
    return tools


async def call_tool(domain_id: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run one domain tool and normalize its result to a JSON object, matching
    what the MCP client returned over HTTP."""
    server = server_for(domain_id)
    if server is None:
        raise DomainUnavailableError(f"The MCP server for domain {domain_id!r} is unavailable")
    try:
        result = await server.call_tool(tool_name, arguments or {})
    except Exception as error:
        raise RuntimeError(f"MCP tool {tool_name!r} returned an error: {str(error)[:300]}") from error
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for content in getattr(result, "content", []) or []:
        text = getattr(content, "text", None)
        if not isinstance(text, str):
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise RuntimeError(f"MCP tool {tool_name!r} returned no structured object")


async def manifest() -> list[dict[str, Any]]:
    """Tool surface per in-process domain server, for /api/mcp/manifest."""
    entries: list[dict[str, Any]] = []
    for domain, server in servers():
        tools = await server.list_tools()
        entries.append(
            {
                "name": domain.mcp.server_name if domain.mcp else domain.id,
                "tools": [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "inputSchema": tool.parameters,
                    }
                    for tool in tools
                ],
            }
        )
    return entries


@asynccontextmanager
async def running_servers():
    """Hold every in-process domain server's own lifespan open for the life of
    the orchestrator, so its background work (cache invalidation, metadata
    refresh) runs here rather than in a separate container."""
    async with AsyncExitStack() as stack:
        for _domain, server in servers():
            # The server's own ASGI app is what drives its configured lifespan;
            # ``server.lifespan`` is FastMCP's aggregate-provider hook and runs
            # none of it. Nothing is served — we only borrow the lifespan.
            app = server.http_app()
            await stack.enter_async_context(app.router.lifespan_context(app))
        yield
