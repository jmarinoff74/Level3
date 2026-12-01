"""Shared async database access for TakGen's own app-state (saved canvases and
saved dashboards) — a general-purpose SQL adapter, not tied to any warehouse
schema. The read-only warehouse data (lab investigations, microbiology QC)
lives entirely behind ``chat_backend/dbx_connector``; this module has nothing
to do with that.

PostgreSQL RDS is the default runtime store. SQLite remains available only as
an explicit local fallback via ``DATABASE_MODE=sqlite``. RDS connections use a
genuinely async psycopg pool
(``psycopg_pool.AsyncConnectionPool``) so that concurrent requests never block
each other on the event loop. The RDS database is expected to expose the same
table/column shape under the configured ``RDS_SCHEMA``. MetriqHub's own
``ref_metric``/``txn_metric_dtl`` warehouse is always additionally reachable
through the hardcoded ``gxp_metric`` schema (``METRIQHUB_SCHEMA`` below) —
that's a fixed fact about the warehouse, not something ``.env`` should have
to configure.

The RDS connection string is read from ``RDS_ASYNC_URI`` (the same env var
name used by Takeda's internal MCP services, so a value lifted straight from
that deployment's config/Secrets Manager works here unmodified). When
``RDS_ASYNC_URI`` isn't set in the environment, it's resolved from AWS
Secrets Manager instead — mirroring
``pic_ai_mcp_shared.stable.storage.rds.build_rds_async_uri_settings``. Both
SQLAlchemy-style (``postgresql+asyncpg://...``) and plain
(``postgresql://...``) URIs are accepted; the ``+asyncpg`` driver suffix is
stripped before handing the conninfo to psycopg.

Which Secrets Manager secret id is used for that fallback depends on
``ENVIRONMENT`` (matching the lower/upper RDS instance split used elsewhere in
the Takeda Insight Center estate):

- ``dev``, ``dev2``, ``sit``, ``test2`` -> ``RDS_ASYNC_URI_ENV2`` (the DEV2/lower
  RDS instance backing the ``gxp_metric`` warehouse in non-prod).
- ``uat``, ``test``, ``prod`` -> ``RDS_ASYNC_URI`` (the standard/prod instance).
- unset or anything else -> ``RDS_ASYNC_URI`` (unchanged default, so existing
  local ``.env`` files that don't set ``ENVIRONMENT`` keep working).

An explicit ``RDS_ASYNC_URI_SECRET_ID`` always overrides this selection. A
direct ``RDS_ASYNC_URI`` value in the environment always wins over Secrets
Manager, regardless of ``ENVIRONMENT`` — the environment-first fallback is
preserved.

The ``po_adh`` source schema is read from its own database through a separate,
read-only pool (``po_adh_connect``/``po_adh_query``): ``PO_ADH_SOURCE_URI``, else
the ``PO_ADH_SOURCE_URI_SECRET_ID`` secret (default ``cr_poc_po_adh_uri``). App
state never moves. Setting the secret id to ``app`` reads po_adh from the app
database instead.

This module has no concept of, or dependency on, any network-bridged
alternative to a direct RDS connection. A machine with no VPC path to RDS
(e.g. a local laptop with no VPN) can still develop against real DEV2 data
via an untracked, gitignored ``local_dev/`` helper that monkeypatches
``connect()``/``pg_bridge_connector.connection.readonly_session()`` at
import time, before the app is loaded — see the parent takeda/CLAUDE.md's
"Local DB Access" recipe. Nothing about that technique is, or should be,
visible from here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from central_reporting_core.secrets import load_secret

LOGGER = logging.getLogger(__name__)

if sys.platform == "win32":
    # psycopg's async pool requires a selector-based loop; Windows' default
    # ProactorEventLoop raises "Psycopg cannot use the 'ProactorEventLoop'..."
    # as soon as a pool connection is opened. Set the process-wide policy at
    # import time — before uvicorn/asyncio.run create their loop — so local
    # Windows development against RDS works the same as it does on Linux.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]

DB_PATH = Path(
    os.getenv("TAKGEN_DB")
    # `PHARMA_DB` is the legacy var; honour it so we don't break local .env files.
    or os.getenv("PHARMA_DB", "data/takgen.db")
).resolve()

RDS_SCHEMA = os.getenv("RDS_SCHEMA", "public")
# MetriqHub's metric warehouse (``ref_metric`` / ``txn_metric_dtl``, queried
# unqualified) always lives in ``gxp_metric`` — that's a fixed fact about the
# warehouse, not a per-environment deployment setting, so it's a constant
# rather than another ``.env`` knob. It's always added to the RDS search_path
# alongside the general-purpose ``RDS_SCHEMA`` above.
METRIQHUB_SCHEMA = "gxp_metric"
# Central Reporting's own app-state (canvases, dashboards, Source Bridge
# sessions/mappings/audit) lives in this existing schema — not a schema this
# app creates itself. See docs/adr/0008-gxp-gen-ai-app-state-schema.md: the
# read-only local-dev bridge role has no database-level CREATE either, so
# app-state tables are provisioned once via
# packages/python/platform-core/migrations/gxp_gen_ai/, never via a runtime
# CREATE SCHEMA/CREATE TABLE call.
GXP_GEN_AI_SCHEMA = "gxp_gen_ai"
RDS_ASYNC_URI_ENV_KEY = "RDS_ASYNC_URI"
RDS_ASYNC_URI_ENV2_SECRET_ID = "RDS_ASYNC_URI_ENV2"
_SECRET_JSON_URI_KEYS = ("rds_async_uri", "async_uri", "uri", "value")
PO_ADH_SOURCE_URI_ENV_KEY = "PO_ADH_SOURCE_URI"
PO_ADH_SOURCE_SECRET_ID_ENV_KEY = "PO_ADH_SOURCE_URI_SECRET_ID"
DEFAULT_PO_ADH_SOURCE_SECRET_ID = "cr_poc_po_adh_uri"
APP_SOURCE_ID = "app"

# ENVIRONMENT aliases that share the lower ("DEV2") RDS instance/secret family
# vs. the standard instance used by UAT/PROD. See module docstring above.
_ENV2_ENVIRONMENT_ALIASES = {"dev", "dev2", "sit", "test2"}
_PRIMARY_ENVIRONMENT_ALIASES = {"uat", "test", "prod"}
# Assumed when ENVIRONMENT is unset, so a missing variable lands on DEV.
_DEFAULT_ENVIRONMENT = "dev"


def _default_rds_secret_id() -> str:
    """Choose the Secrets Manager fallback secret id based on ``ENVIRONMENT``.

    ``RDS_ASYNC_URI_SECRET_ID`` (checked by the caller) always overrides this.
    """
    environment = (os.getenv("ENVIRONMENT") or "").strip().lower()
    if not environment:
        # Unset falls back to DEV, not the UAT/PROD secret: a deployment that
        # forgets the variable should reach the lower environment, never a
        # higher one.
        LOGGER.warning(
            "ENVIRONMENT is unset; assuming %r. Set it explicitly (or "
            "RDS_ASYNC_URI_SECRET_ID) to choose the secret deliberately.",
            _DEFAULT_ENVIRONMENT,
        )
        environment = _DEFAULT_ENVIRONMENT
    if environment in _ENV2_ENVIRONMENT_ALIASES:
        return RDS_ASYNC_URI_ENV2_SECRET_ID
    if environment not in _PRIMARY_ENVIRONMENT_ALIASES:
        LOGGER.warning(
            "ENVIRONMENT=%r is not one of %s; defaulting to the %r Secrets Manager "
            "fallback. Set RDS_ASYNC_URI_SECRET_ID to override explicitly.",
            environment,
            sorted(_ENV2_ENVIRONMENT_ALIASES | _PRIMARY_ENVIRONMENT_ALIASES),
            RDS_ASYNC_URI_ENV_KEY,
        )
    return RDS_ASYNC_URI_ENV_KEY


def database_mode() -> str:
    """Return the explicitly selected database mode.

    The committed runtime is RDS-first. SQLite is retained only for a private,
    ignored local fixture; it must be selected deliberately so a missing RDS
    configuration never silently writes state to a developer machine.
    """
    configured = (os.getenv("DATABASE_MODE") or "").strip().lower()
    if configured in {"rds", "postgres", "postgresql"}:
        return "rds"
    if configured in {"sqlite", "local"}:
        return "sqlite"
    if configured:
        raise RuntimeError("DATABASE_MODE must be 'rds' or 'sqlite'.")
    # Legacy switches remain supported for local compatibility, but the
    # absence of an explicit setting now resolves to RDS.
    if _truthy(os.getenv("USE_SQLITE")):
        return "sqlite"
    return "rds"


def use_rds() -> bool:
    """Whether the configured backend is RDS.

    URI availability is intentionally not checked here: it may resolve from
    AWS Secrets Manager asynchronously. A missing URI fails loudly on connect.
    """
    return database_mode() == "rds"


def use_sqlite() -> bool:
    """Whether the explicitly local-only SQLite fallback is selected."""
    return database_mode() == "sqlite"


def use_postgres_dialect() -> bool:
    """Whether callers should build Postgres SQL (jsonb ``->>``, ``ILIKE``,
    ``MATERIALIZED`` CTEs, trigram search) rather than the SQLite fallback
    dialect. Currently identical to ``use_rds()`` — kept as its own name so
    call sites read as "should I emit Postgres SQL" rather than "is the
    connection mode RDS", which stayed true even back when a second,
    non-``rds`` mode could also talk real Postgres."""
    return use_rds()


def po_adh_source_id() -> str:
    """Where po_adh is read from. Cache keys include it, so sources never share entries."""
    if not use_rds():
        return APP_SOURCE_ID
    if (os.getenv(PO_ADH_SOURCE_URI_ENV_KEY) or "").strip():
        return "uri"
    secret_id = (os.getenv(PO_ADH_SOURCE_SECRET_ID_ENV_KEY) or DEFAULT_PO_ADH_SOURCE_SECRET_ID).strip()
    return APP_SOURCE_ID if secret_id.lower() == APP_SOURCE_ID else f"secret:{secret_id}"


def po_adh_uses_app_database() -> bool:
    return po_adh_source_id() == APP_SOURCE_ID


def source_label() -> str:
    if use_rds():
        return f"postgresql:{RDS_SCHEMA}"
    return f"sqlite:{DB_PATH}"


def _search_path_schemas() -> list[str]:
    """Schemas set on the RDS search_path, in priority order, de-duplicated."""
    ordered = [METRIQHUB_SCHEMA, RDS_SCHEMA, "public"]
    seen: set[str] = set()
    result: list[str] = []
    for schema in ordered:
        if schema not in seen:
            seen.add(schema)
            result.append(schema)
    return result


def quote_ident(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def connect() -> "_PostgresAsyncConnection | _SQLiteAsyncConnection":
    """Return a lazy async connection context manager.

    Construction is cheap and synchronous; the actual connect/checkout work
    (URI resolution, pool checkout, or opening the SQLite file) happens in
    ``__aenter__`` so callers always do ``async with connect() as conn:``.
    """
    if use_rds():
        return _PostgresAsyncConnection()
    return _SQLiteAsyncConnection()


async def rows(cursor: "_PostgresAsyncCursor | _SQLiteAsyncCursor") -> list[dict[str, Any]]:
    return await cursor.fetchall()


async def query(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
    async with connect() as conn:
        cur = await conn.execute(sql, tuple(params))
        return await rows(cur)


def po_adh_connect() -> "_PostgresAsyncConnection | _SQLiteAsyncConnection":
    """Read-only connection to the po_adh source database (the app database when not split)."""
    if po_adh_uses_app_database():
        return connect()
    return _PostgresAsyncConnection(source="po_adh")


async def po_adh_query(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
    async with po_adh_connect() as conn:
        cur = await conn.execute(sql, tuple(params))
        return await rows(cur)


def ensure_database_available() -> None:
    """Require a local DB file only when the explicit SQLite fallback is used."""
    if use_rds():
        return
    if not DB_PATH.exists():
        raise SystemExit(
            f"DATABASE_MODE=sqlite requires a local database at {DB_PATH}. "
            "Use DATABASE_MODE=rds for the standard runtime."
        )


# ---------------------------------------------------------------------------
# RDS_ASYNC_URI resolution — direct env first, then AWS Secrets Manager
# ---------------------------------------------------------------------------

_RDS_ASYNC_URI_CACHE: str | None = None
_RDS_ASYNC_URI_LOCK = asyncio.Lock()


async def _resolve_rds_async_uri() -> str:
    global _RDS_ASYNC_URI_CACHE  # noqa: PLW0603
    if _RDS_ASYNC_URI_CACHE is not None:
        return _RDS_ASYNC_URI_CACHE
    async with _RDS_ASYNC_URI_LOCK:
        if _RDS_ASYNC_URI_CACHE is not None:
            return _RDS_ASYNC_URI_CACHE

        env_value = (os.getenv(RDS_ASYNC_URI_ENV_KEY) or "").strip()
        if env_value:
            _RDS_ASYNC_URI_CACHE = env_value
            return env_value

        secret_id = (os.getenv("RDS_ASYNC_URI_SECRET_ID") or _default_rds_secret_id()).strip()
        secret_value = await asyncio.to_thread(load_secret, secret_id, extra_json_keys=_SECRET_JSON_URI_KEYS)
        if not secret_value:
            message = (
                f"USE_RDS is enabled but {RDS_ASYNC_URI_ENV_KEY} is not set and could not be "
                f"resolved from AWS Secrets Manager (secret id {secret_id!r})."
            )
            raise RuntimeError(message)
        _RDS_ASYNC_URI_CACHE = secret_value
        return secret_value


_PO_ADH_URI_CACHE: dict[str, str] = {}
_PO_ADH_URI_LOCK = asyncio.Lock()


async def resolve_po_adh_source_uri() -> str:
    source = po_adh_source_id()
    if source in _PO_ADH_URI_CACHE:
        return _PO_ADH_URI_CACHE[source]
    async with _PO_ADH_URI_LOCK:
        if source in _PO_ADH_URI_CACHE:
            return _PO_ADH_URI_CACHE[source]
        value = (os.getenv(PO_ADH_SOURCE_URI_ENV_KEY) or "").strip()
        if not value:
            secret_id = source.removeprefix("secret:")
            value = await asyncio.to_thread(load_secret, secret_id, extra_json_keys=_SECRET_JSON_URI_KEYS) or ""
            if not value:
                raise RuntimeError(
                    f"po_adh source URI could not be resolved from AWS Secrets Manager (secret id {secret_id!r})."
                )
        _PO_ADH_URI_CACHE[source] = value
        return value


def _normalize_psycopg_conninfo(uri: str) -> str:
    """Strip a SQLAlchemy-style ``+driver`` suffix (e.g. ``+asyncpg``) for psycopg."""
    scheme, sep, rest = uri.partition("://")
    if not sep or "+" not in scheme:
        return uri
    return f"{scheme.split('+', 1)[0]}://{rest}"


# ---------------------------------------------------------------------------
# Postgres — genuinely async connection pool
#
# Opening a fresh TCP + auth handshake per query is fine for local SQLite but
# expensive against RDS (especially over a VPN/VPC hop). A real asyncio pool
# (vs. a sync pool checked out per-thread) means one FastAPI worker process
# can serve many concurrent users without any request blocking another on
# DB I/O. Pool defaults mirror the internal MCP services
# (pic_ai_mcp_shared.stable.storage.rds / config_env): no pool_pre_ping
# (skips an extra round trip per checkout), periodic recycling instead.
# ---------------------------------------------------------------------------

_PG_POOL: Any = None
_PG_POOL_LOCK = asyncio.Lock()
_PG_POOL_URI: str | None = None
_PO_ADH_POOL: Any = None
_PO_ADH_POOL_LOCK = asyncio.Lock()
_PO_ADH_POOL_URI: str | None = None
# The po_adh source is someone else's database: every session is read-only and bounded.
PO_ADH_SESSION_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout={timeout_ms}"


async def _build_pg_pool_async(uri: str) -> Any:
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    async def _configure(conn: Any) -> None:
        await conn.execute(f"SET search_path TO {', '.join(quote_ident(s) for s in _search_path_schemas())}")

    pool = AsyncConnectionPool(
        _normalize_psycopg_conninfo(uri),
        min_size=int(os.getenv("RDS_POOL_MIN_SIZE", "1")),
        max_size=int(os.getenv("RDS_POOL_MAX_SIZE", "10")),
        max_idle=float(os.getenv("RDS_POOL_MAX_IDLE_SECONDS", "300")),
        max_lifetime=float(os.getenv("RDS_POOL_MAX_LIFETIME_SECONDS", "1800")),
        kwargs={"autocommit": True, "row_factory": dict_row},
        configure=_configure,
        open=False,
    )
    await pool.open()
    return pool


async def _get_pg_pool_async(uri: str) -> Any:
    global _PG_POOL, _PG_POOL_URI  # noqa: PLW0603
    if _PG_POOL is not None and _PG_POOL_URI == uri:
        return _PG_POOL
    async with _PG_POOL_LOCK:
        if _PG_POOL is None or _PG_POOL_URI != uri:
            if _PG_POOL is not None:
                await _PG_POOL.close()
            _PG_POOL = await _build_pg_pool_async(uri)
            _PG_POOL_URI = uri
    return _PG_POOL


async def _get_po_adh_pool_async(uri: str) -> Any:
    global _PO_ADH_POOL, _PO_ADH_POOL_URI  # noqa: PLW0603
    if _PO_ADH_POOL is not None and _PO_ADH_POOL_URI == uri:
        return _PO_ADH_POOL
    async with _PO_ADH_POOL_LOCK:
        if _PO_ADH_POOL is None or _PO_ADH_POOL_URI != uri:
            from psycopg.rows import dict_row
            from psycopg_pool import AsyncConnectionPool

            if _PO_ADH_POOL is not None:
                await _PO_ADH_POOL.close()
            timeout_ms = int(os.getenv("PO_ADH_STATEMENT_TIMEOUT_SECONDS", "120")) * 1000
            pool = AsyncConnectionPool(
                _normalize_psycopg_conninfo(uri),
                min_size=0,
                max_size=int(os.getenv("PO_ADH_POOL_MAX_SIZE", "5")),
                max_idle=float(os.getenv("RDS_POOL_MAX_IDLE_SECONDS", "300")),
                max_lifetime=float(os.getenv("RDS_POOL_MAX_LIFETIME_SECONDS", "1800")),
                kwargs={
                    "autocommit": True,
                    "row_factory": dict_row,
                    "application_name": "central-reporting-po-adh",
                    "options": PO_ADH_SESSION_OPTIONS.format(timeout_ms=timeout_ms),
                },
                open=False,
            )
            await pool.open()
            _PO_ADH_POOL, _PO_ADH_POOL_URI = pool, uri
    return _PO_ADH_POOL


async def close_pg_pool() -> None:
    """Dispose the process-wide Postgres pools (call on app shutdown)."""
    global _PG_POOL, _PG_POOL_URI, _PO_ADH_POOL, _PO_ADH_POOL_URI  # noqa: PLW0603
    async with _PG_POOL_LOCK:
        if _PG_POOL is not None:
            await _PG_POOL.close()
        _PG_POOL = None
        _PG_POOL_URI = None
    async with _PO_ADH_POOL_LOCK:
        if _PO_ADH_POOL is not None:
            await _PO_ADH_POOL.close()
        _PO_ADH_POOL = None
        _PO_ADH_POOL_URI = None


class _PostgresAsyncCursor:
    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    async def fetchall(self) -> list[dict[str, Any]]:
        raw = await self._cursor.fetchall()
        return [_normalize_row(r) for r in raw]


class _PostgresAsyncConnection:
    """Checks a connection out of the shared async pool on ``__aenter__``.

    Returns it (not closes it) on ``__aexit__``, so repeated ``connect()``
    calls reuse warm connections instead of paying a fresh TCP + auth
    handshake every time. ``search_path`` is set once per physical
    connection via the pool's ``configure`` hook, not on every checkout.
    """

    def __init__(self, source: str = APP_SOURCE_ID) -> None:
        self._source = source
        self._ctx: Any = None
        self._conn: Any = None

    async def __aenter__(self) -> "_PostgresAsyncConnection":
        if self._source == "po_adh":
            pool = await _get_po_adh_pool_async(await resolve_po_adh_source_uri())
        else:
            pool = await _get_pg_pool_async(await _resolve_rds_async_uri())
        self._ctx = pool.connection()
        self._conn = await self._ctx.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._ctx.__aexit__(exc_type, exc, tb)

    async def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _PostgresAsyncCursor:
        cursor = await self._conn.execute(_to_psycopg_sql(sql), tuple(params))
        return _PostgresAsyncCursor(cursor)


def _to_psycopg_sql(sql: str) -> str:
    # Project queries use sqlite/qmark placeholders. Keep call sites portable.
    return sql.replace("?", "%s")


# ---------------------------------------------------------------------------
# SQLite — wrapped in the same async interface via a worker thread, so call
# sites don't need to branch on which backend is active.
# ---------------------------------------------------------------------------


def _sqlite_connect() -> sqlite3.Connection:
    # check_same_thread=False: each call on this connection is individually
    # dispatched via asyncio.to_thread, which may land on a different worker
    # thread than the one that opened the connection (the default executor
    # doesn't pin a coroutine to one thread across awaits). Safe here because
    # _SQLiteAsyncConnection only ever awaits one operation on `conn` at a
    # time — never concurrently from multiple threads.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


class _SQLiteAsyncCursor:
    def __init__(self, cursor: sqlite3.Cursor) -> None:
        self._cursor = cursor

    async def fetchall(self) -> list[dict[str, Any]]:
        raw = await asyncio.to_thread(self._cursor.fetchall)
        return [_normalize_row(r) for r in raw]


class _SQLiteAsyncConnection:
    def __init__(self) -> None:
        self._conn: sqlite3.Connection | None = None

    async def __aenter__(self) -> "_SQLiteAsyncConnection":
        self._conn = await asyncio.to_thread(_sqlite_connect)
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        assert self._conn is not None
        try:
            # sqlite3 opens an implicit transaction on the first write; commit
            # (or roll back on error) before closing — mirrors sqlite3.Connection's
            # own context-manager semantics, which the sync code relied on.
            if exc_type is None:
                await asyncio.to_thread(self._conn.commit)
            else:
                await asyncio.to_thread(self._conn.rollback)
        finally:
            await asyncio.to_thread(self._conn.close)

    async def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _SQLiteAsyncCursor:
        assert self._conn is not None
        cursor = await asyncio.to_thread(self._conn.execute, sql, tuple(params))
        return _SQLiteAsyncCursor(cursor)


def _normalize_row(row: Any) -> dict[str, Any]:
    raw = dict(row)
    return {k: _normalize_value(v) for k, v in raw.items()}


def _normalize_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "t", "yes", "y", "on"}
