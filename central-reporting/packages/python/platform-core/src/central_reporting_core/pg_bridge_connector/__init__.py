"""Governed, scoped arbitrary-SQL Postgres connector for Source Bridge lineage
tracing — see ``docs/adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md``
and ``docs/adr/0005-fold-source-bridge-into-agent-orchestrator.md``.

This package is importable ONLY from ``central_reporting_agent.bridge`` (a
subpackage of ``apps/agent-orchestrator``). It must never be imported by any
other module in ``apps/agent-orchestrator`` or by ``apps/mcp-services``, and
never registered as an MCP tool — enforced by
``tools/python/check_pg_bridge_isolation.py``. The main chat agent reaches
bridge-ingested datasets exclusively through
``central_reporting_agent.bridge.chat_surface`` (fixed binding shapes, never
free SQL) — a deliberate 2026-07 relaxation of ADR-0004's original
"never reachable from the main chat agent" stance; see that module's
docstring. The guardrails below (statement-shape validation, a dedicated
read-only credential, timeouts, row caps, and audit logging) make the
exception testable, but the import boundary is what keeps it scoped at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import audit, scope
from .connection import run_validated_query
from .query_validator import (
    OUTER_ROW_ALIAS,
    LookupJoin,
    extract_lookup_value_targets,
    filter_equates_column,
    plan_lookup_joins,
    validate,
    validate_scalar_aggregate,
)

__all__ = [
    "AgentSqlResult",
    "LookupJoin",
    "OUTER_ROW_ALIAS",
    "audit",
    "execute_agent_sql",
    "extract_lookup_value_targets",
    "filter_equates_column",
    "plan_lookup_joins",
    "scope",
    "validate",
    "validate_scalar_aggregate",
]


@dataclass(frozen=True)
class AgentSqlResult:
    ok: bool
    reason: str | None = None
    columns: list[str] | None = None
    rows: list[dict[str, Any]] | None = None
    row_count: int = 0
    truncated: bool = False


async def execute_agent_sql(sql_text: str, *, session_id: str, row_cap: int | None = None) -> AgentSqlResult:
    """Validate, execute, and audit one agent-authored SQL string.

    This is the single entrypoint the Source Bridge agent's ``run_readonly_sql``
    tool should call — it always validates before executing and always writes
    an audit row (success or failure), so no caller path can execute
    unvalidated or unaudited SQL through this connector. ``row_cap`` lifts the
    default cap for server-authored queries (still clamped to MAX_ROW_CAP).
    """
    if row_cap is None:
        validation = validate(sql_text, allowed_schemas=scope.is_schema_allowed)
    else:
        validation = validate(sql_text, allowed_schemas=scope.is_schema_allowed, row_cap=row_cap)
    if not validation.ok or validation.sql is None:
        await audit.record(session_id=session_id, sql_text=sql_text, ok=False, error_text=validation.reason)
        return AgentSqlResult(ok=False, reason=validation.reason)

    try:
        if row_cap is None:
            outcome = await run_validated_query(validation.sql)
        else:
            outcome = await run_validated_query(validation.sql, row_cap=row_cap)
    except Exception as error:  # noqa: BLE001 - always audited, then re-surfaced to the caller
        await audit.record(session_id=session_id, sql_text=validation.sql, ok=False, error_text=str(error))
        return AgentSqlResult(ok=False, reason=f"query execution failed: {error}")

    await audit.record(
        session_id=session_id,
        sql_text=validation.sql,
        row_count=outcome.row_count,
        truncated=outcome.truncated,
        duration_ms=outcome.duration_ms,
        ok=True,
    )
    return AgentSqlResult(
        ok=True,
        columns=outcome.columns,
        rows=outcome.rows,
        row_count=outcome.row_count,
        truncated=outcome.truncated,
    )
