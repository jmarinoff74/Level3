"""Runtime services the framework lends to domains.

A domain's code can't hold the app's MCP connections — those belong to the
chat server's lifecycle. The orchestrator installs one caller at startup and
domains reach their own MCP tools through it by domain id, so nothing has to
look a server up by a hardcoded name.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

# (domain_id, tool_name, arguments) -> the tool's structured payload
DomainToolCaller = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]

_caller: DomainToolCaller | None = None


def configure_mcp_tool_caller(caller: DomainToolCaller | None) -> None:
    global _caller  # noqa: PLW0603
    _caller = caller


def has_mcp_tool_caller() -> bool:
    return _caller is not None


async def call_mcp_tool(domain_id: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    if _caller is None:
        raise RuntimeError(f"no MCP connection is available for domain {domain_id!r}")
    return await _caller(domain_id, tool_name, arguments or {})
