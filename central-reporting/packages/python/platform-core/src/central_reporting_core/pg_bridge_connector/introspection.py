"""Safe, parameterized schema-exploration helpers — the agent's first choice
before falling back to ``query_validator``-gated free-text SQL.

Every query here is fixed, code-authored SQL against ``information_schema``
with bound parameters (never string-interpolated caller input for values).
The only place a caller-influenced identifier is spliced into SQL text is
``sample_rows()``'s table/schema name, and even there it is only ever
double-quote-escaped via ``central_reporting_core.db.quote_ident`` after being
checked against the configured schema allow-list — never raw.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from central_reporting_core.db import quote_ident

from . import scope
from .connection import readonly_session, source_for_schemas

# Matches common backup/test table-naming conventions (bkp/bak/backup, tst/test,
# old, temp/tmp, copy — as a whole token, optionally suffixed with digits, e.g.
# "sample_bkp", "sample_bkp2", "tst_sample", "sample_old3") so the search/list
# tools can hide noise by default without a hardcoded table-name allow/deny list.
_BACKUP_OR_TEST_RE = re.compile(r"(?:^|_)(bkp|bak|backup|tst|test|old|temp|tmp|copy)\d*(?:_|$)", re.IGNORECASE)


def is_likely_backup_or_test(table_name: str) -> bool:
    return bool(_BACKUP_OR_TEST_RE.search(table_name))


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    data_type: str
    is_nullable: bool
    ordinal_position: int


@dataclass(frozen=True)
class TableInfo:
    schema: str
    name: str
    table_type: str


@dataclass(frozen=True)
class SearchHit:
    schema: str
    table: str
    matched_on: str  # "table" | "column"
    column: str | None


async def list_schemas() -> list[str]:
    """Return the allow-listed schemas that actually exist — every schema on
    the instance (except the hard exclusions) in wildcard mode, or just the
    explicitly configured ones otherwise."""
    if scope.is_wildcard_mode():
        async with readonly_session() as conn:
            cursor = await conn.execute("SELECT schema_name FROM information_schema.schemata ORDER BY schema_name")
            rows = await cursor.fetchall()
        return [row["schema_name"] for row in rows if scope.is_schema_allowed(row["schema_name"])]

    configured = scope.allowed_schemas()
    async with readonly_session() as conn:
        cursor = await conn.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name = ANY(%s) ORDER BY schema_name",
            (list(configured),),
        )
        rows = await cursor.fetchall()
    return [row["schema_name"] for row in rows]


async def list_tables(schema: str) -> list[TableInfo]:
    if not scope.is_schema_allowed(schema):
        raise ValueError(f"schema {schema!r} is not in the configured allow-list")
    async with readonly_session(source=source_for_schemas({schema})) as conn:
        cursor = await conn.execute(
            "SELECT table_schema, table_name, table_type FROM information_schema.tables "
            "WHERE table_schema = %s AND table_type IN ('BASE TABLE', 'VIEW') "
            "ORDER BY table_name",
            (schema,),
        )
        rows = await cursor.fetchall()
    return [TableInfo(schema=row["table_schema"], name=row["table_name"], table_type=row["table_type"]) for row in rows]


async def list_all_tables() -> list[TableInfo]:
    """Every table/view across every allow-listed schema — the base set the
    conversational mapping UI fuzzy-matches a user's free-text description
    against (see ``central_reporting_agent.bridge.fuzzy_search``)."""
    tables: list[TableInfo] = []
    for schema in await list_schemas():
        tables.extend(await list_tables(schema))
    return tables


async def search_schema(
    term: str,
    *,
    schema: str | None = None,
    include_backup_or_test: bool = False,
    limit: int = 30,
) -> list[SearchHit]:
    """Search table *and* column names for ``term`` (Postgres ``ILIKE``,
    parameterized — not the free-text SQL path) across one schema, or every
    allow-listed schema if none is given.

    This is how the agent finds real candidates instead of guessing from a
    table's own name alone — e.g. searching "inventory" across a schema
    surfaces every table/column that actually mentions it, backup/test
    tables excluded by default.
    """
    term = term.strip()
    if not term:
        return []
    schemas = [schema] if schema else await list_schemas()
    for candidate_schema in schemas:
        if not scope.is_schema_allowed(candidate_schema):
            raise ValueError(f"schema {candidate_schema!r} is not in the configured allow-list")

    pattern = f"%{term}%"
    async with readonly_session() as conn:
        table_cursor = await conn.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema = ANY(%s) AND table_type IN ('BASE TABLE', 'VIEW') "
            "AND table_name ILIKE %s ORDER BY table_name LIMIT %s",
            (schemas, pattern, limit),
        )
        table_rows = await table_cursor.fetchall()
        column_cursor = await conn.execute(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = ANY(%s) AND column_name ILIKE %s ORDER BY table_name LIMIT %s",
            (schemas, pattern, limit),
        )
        column_rows = await column_cursor.fetchall()

    hits = [
        SearchHit(schema=row["table_schema"], table=row["table_name"], matched_on="table", column=None)
        for row in table_rows
    ]
    hits += [
        SearchHit(schema=row["table_schema"], table=row["table_name"], matched_on="column", column=row["column_name"])
        for row in column_rows
    ]
    if not include_backup_or_test:
        hits = [hit for hit in hits if not is_likely_backup_or_test(hit.table)]
    return hits[:limit]


async def describe_table(schema: str, table: str) -> list[ColumnInfo]:
    if not scope.is_schema_allowed(schema):
        raise ValueError(f"schema {schema!r} is not in the configured allow-list")
    async with readonly_session(source=source_for_schemas({schema})) as conn:
        cursor = await conn.execute(
            "SELECT column_name, data_type, is_nullable, ordinal_position "
            "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
            "ORDER BY ordinal_position",
            (schema, table),
        )
        rows = await cursor.fetchall()
    if not rows:
        raise ValueError(f"table {schema}.{table} was not found (or has no columns)")
    return [
        ColumnInfo(
            name=row["column_name"],
            data_type=row["data_type"],
            is_nullable=row["is_nullable"] == "YES",
            ordinal_position=row["ordinal_position"],
        )
        for row in rows
    ]


async def sample_rows(schema: str, table: str, *, limit: int = 20) -> list[dict[str, Any]]:
    """Preview a handful of rows from a table already confirmed via
    ``list_tables``/``describe_table`` — used by the agent to sanity-check a
    lineage candidate before asking the human to confirm it.
    """
    if not scope.is_schema_allowed(schema):
        raise ValueError(f"schema {schema!r} is not in the configured allow-list")
    # describe_table() raises if the table doesn't exist in this schema, so a
    # caller can't use this to probe for tables outside what introspection
    # already surfaced.
    await describe_table(schema, table)
    capped_limit = max(1, min(int(limit), 100))
    qualified = f"{quote_ident(schema)}.{quote_ident(table)}"
    async with readonly_session(source=source_for_schemas({schema})) as conn:
        cursor = await conn.execute(f"SELECT * FROM {qualified} LIMIT %s", (capped_limit,))  # noqa: S608
        rows = await cursor.fetchall()
    return rows
