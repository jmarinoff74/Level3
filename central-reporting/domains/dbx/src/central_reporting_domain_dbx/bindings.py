"""Live values inside note prose, computed from allow-listed DBX tables.

Delegates to the connector's own resolver so the "no SQL text, allow-list
only" boundary still holds for identifiers that come from an external system.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.framework.bindings import BindingResult


class DbxBindings:
    """``BindingResolver`` for ``source: "dbx"`` note bindings."""

    async def resolve(self, raw: dict[str, Any]) -> BindingResult:
        from central_reporting_core.dbx_connector import note_bindings

        result = await note_bindings.resolve_binding(raw)
        return BindingResult(ok=result.ok, value=result.value, reason=result.reason)

    def cache_tables(self, raw: dict[str, Any]) -> tuple[str, ...]:
        table = raw.get("table")
        return (table,) if isinstance(table, str) else ()
