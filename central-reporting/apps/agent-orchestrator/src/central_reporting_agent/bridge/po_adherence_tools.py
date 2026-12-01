"""The orchestrator's thin adapter over the shared PO-adherence domain
implementation (``central_reporting_core.po_adherence``).

The question-answering TOOLS now live in the Order Adherence MCP service
(``central_reporting_mcp.po_adherence_server``) — the chat agent reaches
them over MCP exactly like the metric warehouse. What stays here is only
what the PLATFORM itself needs in-process, executed through the bridge's
audited ``execute_agent_sql`` path:

* ``entity_lookup`` — the REST vocabulary route and ingest-time custom
  filter seeding.
* ``run_open_sql`` — the chat agent's open read-only SQL connector tool.
"""

from __future__ import annotations

from typing import Any

from central_reporting_core import po_adherence as core
from central_reporting_core.pg_bridge_connector import execute_agent_sql

# Re-exported so existing callers/tests keep one import site.
DOMAIN_REFERENCE = core.DOMAIN_REFERENCE
PoAdherenceToolError = core.PoAdherenceError


async def _audited_executor(sql: str, *, intent: str) -> core.ExecResult:
    result = await execute_agent_sql(sql, session_id=f"chat:{intent}")
    return core.ExecResult(
        ok=result.ok,
        reason=result.reason,
        columns=result.columns or [],
        rows=result.rows or [],
        row_count=result.row_count,
        truncated=result.truncated,
    )


async def entity_lookup(*, force_refresh: bool = False) -> dict[str, Any]:
    return await core.entity_lookup(executor=_audited_executor, force_refresh=force_refresh)


async def run_open_sql(*, sql: str, limit: int | None = None) -> dict[str, Any]:
    return await core.run_open_sql(executor=_audited_executor, sql=sql, limit=limit)
