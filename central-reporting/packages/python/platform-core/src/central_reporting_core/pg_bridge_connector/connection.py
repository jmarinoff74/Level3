"""Execution transport for validated Source Bridge queries.

Every call here receives SQL text that has already passed
``query_validator.validate()`` — this module never validates statement shape
itself, it only adds the runtime guardrails that don't belong in the parser:
a read-only transaction, a statement timeout, and a client-side row cap as a
second, independent layer beneath the AST-injected ``LIMIT``.

Credential resolution: an explicit ``BRIDGE_PG_RO_URI`` env var, if set, always
wins. Otherwise — per-request, "no dedicated role yet" simplification — this
reuses the same ``RDS_ASYNC_URI`` the rest of the app connects with (via
``central_reporting_core.db``'s resolver), rather than requiring a separate
``BRIDGE_PG_RO_CREDENTIALS`` Secrets Manager entry that hasn't been
provisioned. ADR-0004 calls for a dedicated read-only role instead; revisit
this once one exists. Kept as a wholly separate connection pool from
``db.py``'s ``_PG_POOL`` so this connector's sessions are still observably
distinct in RDS's own `pg_stat_activity` (by `application_name`), even though
the underlying credential is currently shared.

Queries that reference only ``po_adh`` run against the po_adh source database
(see ``central_reporting_core.db.po_adh_source_id``) through their own pool;
everything else, including mixed-schema queries, stays on the app database.

This module has no concept of any network-bridged alternative to a direct
pool connection — a machine with no VPC path to RDS develops against real
data via an untracked ``local_dev/`` helper that monkeypatches
``readonly_session()`` itself at import time, before the app is loaded (see
the parent takeda/CLAUDE.md's "Local DB Access" recipe). Nothing about that
technique belongs here.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Any

LOGGER = logging.getLogger(__name__)

BRIDGE_PG_RO_URI_ENV_KEY = "BRIDGE_PG_RO_URI"

APPLICATION_NAME = "central-reporting-bridge"
DEFAULT_STATEMENT_TIMEOUT_SECONDS = int(os.getenv("BRIDGE_PG_STATEMENT_TIMEOUT_SECONDS", "20"))
DEFAULT_ROW_READ_CAP = int(os.getenv("BRIDGE_PG_ROW_READ_CAP", "500"))


@dataclass(frozen=True)
class QueryOutcome:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: float


def _normalize_conninfo(uri: str) -> str:
    scheme, sep, rest = uri.partition("://")
    if not sep or "+" not in scheme:
        return uri
    return f"{scheme.split('+', 1)[0]}://{rest}"


APP_SOURCE = "app"
PO_ADH_SOURCE = "po_adh"


def source_for_schemas(schemas: set[str]) -> str:
    from central_reporting_core.db import po_adh_uses_app_database

    if schemas == {PO_ADH_SOURCE} and not po_adh_uses_app_database():
        return PO_ADH_SOURCE
    return APP_SOURCE


def source_for_sql(sql: str) -> str:
    """Routes on the schemas a validated statement reads; unqualified or mixed reads stay on the app database."""
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return APP_SOURCE
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    tables = [t for t in tree.find_all(exp.Table) if t.name and t.name not in ctes]
    if not tables or any(not t.db for t in tables):
        return APP_SOURCE
    return source_for_schemas({t.db for t in tables})


_URI_CACHE: str | None = None
_URI_LOCK = asyncio.Lock()


async def _resolve_ro_uri(source: str = APP_SOURCE) -> str:
    global _URI_CACHE  # noqa: PLW0603
    if source == PO_ADH_SOURCE:
        from central_reporting_core.db import resolve_po_adh_source_uri

        return await resolve_po_adh_source_uri()
    if _URI_CACHE is not None:
        return _URI_CACHE
    async with _URI_LOCK:
        if _URI_CACHE is not None:
            return _URI_CACHE

        env_value = (os.getenv(BRIDGE_PG_RO_URI_ENV_KEY) or "").strip()
        if env_value:
            _URI_CACHE = env_value
            return env_value

        from central_reporting_core.db import _resolve_rds_async_uri

        shared_uri = await _resolve_rds_async_uri()
        _URI_CACHE = shared_uri
        return shared_uri


_POOLS: dict[str, Any] = {}
_POOL_URIS: dict[str, str] = {}
_POOL_LOCK = asyncio.Lock()


async def _apply_search_path(conn: Any, search_path: str | None) -> None:
    """Scope a pooled connection's search_path, leaving it out of a transaction.

    Restricting search_path per physical connection is the second,
    connection-level layer of schema scoping — independent of query_validator's
    AST-based check on schema-qualified references. ``search_path`` is None in
    wildcard mode (see scope.search_path_clause), leaving Postgres' own default
    in place.

    The commit is required, not cosmetic. The pool builds connections with
    autocommit=False, so the SET opens a transaction; psycopg then rejects any
    connection its ``configure`` callback leaves in a transaction, discarding it
    with "connection left in status INTRANS by configure function". Every
    connection was discarded on creation, so the pool never handed one out and
    every caller failed with "couldn't get a connection after 30.00 sec".
    Committing is safe: SET is session-level, not transactional, so the scoped
    search_path survives.
    """
    if search_path is None:
        return
    await conn.execute(f"SET search_path TO {search_path}")
    await conn.commit()


async def _build_pool(uri: str, source: str = APP_SOURCE) -> Any:
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from central_reporting_core.pg_bridge_connector import scope

    search_path = scope.search_path_clause()

    async def _configure(conn: Any) -> None:
        await _apply_search_path(conn, search_path)

    pool = AsyncConnectionPool(
        _normalize_conninfo(uri),
        min_size=int(os.getenv("BRIDGE_PG_POOL_MIN_SIZE", "0")),
        max_size=int(os.getenv("BRIDGE_PG_POOL_MAX_SIZE", "5")),
        max_idle=float(os.getenv("BRIDGE_PG_POOL_MAX_IDLE_SECONDS", "120")),
        kwargs={
            "autocommit": False,
            "row_factory": dict_row,
            "application_name": APPLICATION_NAME,
            **({"options": "-c default_transaction_read_only=on"} if source == PO_ADH_SOURCE else {}),
        },
        configure=_configure,
        open=False,
    )
    await pool.open()
    return pool


async def _get_pool(source: str = APP_SOURCE) -> Any:
    uri = await _resolve_ro_uri(source)
    if source in _POOLS and _POOL_URIS.get(source) == uri:
        return _POOLS[source]
    async with _POOL_LOCK:
        if source not in _POOLS or _POOL_URIS.get(source) != uri:
            if source in _POOLS:
                await _POOLS[source].close()
            _POOLS[source] = await _build_pool(uri, source)
            _POOL_URIS[source] = uri
    return _POOLS[source]


async def close_pool() -> None:
    async with _POOL_LOCK:
        for pool in _POOLS.values():
            await pool.close()
        _POOLS.clear()
        _POOL_URIS.clear()


class _ReadOnlySession:
    """Checks out a pool connection, forces it READ ONLY with a statement
    timeout, and always rolls back — shared by both the validated-SQL path
    and the fixed, code-authored introspection queries in ``introspection.py``.
    """

    def __init__(self, statement_timeout_seconds: int, source: str = APP_SOURCE) -> None:
        self._statement_timeout_seconds = statement_timeout_seconds
        self._source = source
        self._ctx: Any = None
        self._conn: Any = None

    async def __aenter__(self) -> Any:
        pool = await _get_pool(self._source)
        self._ctx = pool.connection()
        self._conn = await self._ctx.__aenter__()
        await self._conn.execute("SET TRANSACTION READ ONLY")
        await self._conn.execute(f"SET LOCAL statement_timeout = {int(self._statement_timeout_seconds) * 1000}")
        return self._conn

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        # Read-only session; there is never anything to commit.
        await self._conn.rollback()
        await self._ctx.__aexit__(exc_type, exc, tb)


def readonly_session(
    statement_timeout_seconds: int = DEFAULT_STATEMENT_TIMEOUT_SECONDS, *, source: str = APP_SOURCE
) -> "_ReadOnlySession":
    return _ReadOnlySession(statement_timeout_seconds, source)


async def run_validated_query(
    validated_sql: str,
    *,
    row_cap: int = DEFAULT_ROW_READ_CAP,
    statement_timeout_seconds: int = DEFAULT_STATEMENT_TIMEOUT_SECONDS,
) -> QueryOutcome:
    """Execute SQL that has already passed ``query_validator.validate()``.

    Callers must pass the ``sql`` returned by ``validate()`` — never raw user
    text — since this module does no statement-shape checking of its own.
    Every connection is set ``READ ONLY`` with a bounded ``statement_timeout``
    before the query runs, and the row cap is enforced again here on the
    client side, independent of the AST-injected ``LIMIT``.

    Direct RDS is deliberately ungated — real Postgres handles its own
    concurrency. The local-dev Lambda-bridge technique (whose 30s gateway cap
    made a cold dashboard's concurrent pack queries starve each other) adds
    its own concurrency gate inside the untracked ``local_dev/`` patch, not
    here.
    """
    return await _run_validated_query_now(
        validated_sql,
        row_cap=row_cap,
        statement_timeout_seconds=statement_timeout_seconds,
    )


async def _run_validated_query_now(
    validated_sql: str,
    *,
    row_cap: int,
    statement_timeout_seconds: int,
) -> QueryOutcome:
    import time

    started = time.monotonic()
    async with readonly_session(statement_timeout_seconds, source=source_for_sql(validated_sql)) as conn:
        cursor = await conn.execute(validated_sql)
        raw_rows = await cursor.fetchmany(row_cap + 1)
        columns = [d[0] for d in cursor.description] if cursor.description else []

    truncated = len(raw_rows) > row_cap
    limited_rows = raw_rows[:row_cap]
    duration_ms = (time.monotonic() - started) * 1000
    return QueryOutcome(
        columns=columns,
        rows=limited_rows,
        row_count=len(limited_rows),
        truncated=truncated,
        duration_ms=duration_ms,
    )
