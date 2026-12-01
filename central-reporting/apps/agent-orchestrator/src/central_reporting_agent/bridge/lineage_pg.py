"""Postgres lineage — the source BYOP traces against today.

Lives inside the bridge package because it imports ``pg_bridge_connector``,
which ADR-0004/0005 confines here. It is the default ``LineageProvider``: a
domain that can trace another source registers its own and the tracing agent,
its questions and the session lifecycle are unchanged.
"""

from __future__ import annotations

from typing import Any

from central_reporting_core.pg_bridge_connector import execute_agent_sql, introspection

from central_reporting_agent.framework import lineage


class PostgresLineage:
    """``LineageProvider`` over the governed, allow-listed Postgres reader."""

    async def list_schemas(self) -> list[str]:
        return await introspection.list_schemas()

    async def list_tables(self, schema: str) -> list[lineage.TableRef]:
        return [
            lineage.TableRef(schema=table.schema, name=table.name, table_type=table.table_type)
            for table in await introspection.list_tables(schema)
        ]

    async def search_schema(self, term: str, *, schema: str | None = None) -> list[lineage.SchemaHit]:
        return [
            lineage.SchemaHit(schema=hit.schema, table=hit.table, column=hit.column, matched_on=hit.matched_on)
            for hit in await introspection.search_schema(term, schema=schema)
        ]

    async def describe_table(self, schema: str, table: str) -> list[lineage.ColumnRef]:
        return [
            lineage.ColumnRef(name=column.name, data_type=column.data_type, is_nullable=column.is_nullable)
            for column in await introspection.describe_table(schema, table)
        ]

    async def sample_rows(self, schema: str, table: str, *, limit: int = 20) -> list[dict[str, Any]]:
        return await introspection.sample_rows(schema, table, limit=limit)

    async def run_readonly_sql(self, sql: str, *, session_id: str) -> lineage.SqlResult:
        result = await execute_agent_sql(sql, session_id=session_id)
        return lineage.SqlResult(
            ok=result.ok,
            columns=list(result.columns or []),
            rows=list(result.rows or []),
            truncated=bool(result.truncated),
            reason=result.reason,
        )

    def is_likely_backup_or_test(self, table_name: str) -> bool:
        return introspection.is_likely_backup_or_test(table_name)


lineage.register_default(PostgresLineage())
