"""Client(s) for real Databricks/EDB access, behind one ``fetch(spec)`` seam.

Three transports, selected by ``DBX_TRANSPORT`` (falls back to ``mock`` so the
app always runs with zero credentials):

  mock          in-memory fixture (``mock_backend``), no credentials needed.
  gateway       the EDB PostgREST-style gateway, reached via a service-
                principal OAuth2 client-credentials flow scoped per request
                to the table(s) being read via a Unity Catalog
                ``authorization_details`` claim (see the ``fetch_edb_api``
                Lambda this mirrors — without its hardcoded-credential
                anti-pattern). Requires a Unity Catalog grant on the service
                principal for the target tables.
  sql_warehouse direct Databricks SQL via a SQL warehouse
                (``databricks-sql-connector``), authenticated as whichever
                person is running this backend process — either their own
                OAuth U2M browser login (no static secret) or a personal
                access token. Use this when you have personal Databricks
                workspace access to the target tables but the app's service
                principal does not (yet) have a Unity Catalog grant.

In every case, ``fetch()`` only ever receives an already-``query_spec.
validate()``-approved ``QuerySpec`` — table/column names come solely from
``catalog.py``'s closed allow-list, never a caller-supplied raw string. The
transport choice changes how a request is *sent*, never what's allowed.

Gateway config is env-first, then AWS Secrets Manager — same shape as
``RDS_ASYNC_URI`` in ``chat_backend/db.py``:

  DBX_TRANSPORT                "mock" | "gateway" | "sql_warehouse". If unset,
                               inferred as "gateway" when USE_DBX is truthy
                               and DBX_BASE_URL is set (back-compat with
                               configs written before this variable existed),
                               else "mock".
  DBX_BASE_URL                EDB gateway root, e.g. https://edb.example.com
  DBX_OAUTH_TOKEN_URL         OAuth2 token endpoint
  DBX_SP_CLIENT_ID / _SECRET  service-principal credentials (env)
  DBX_SECRET_NAME             AWS Secrets Manager secret id holding a JSON
                               object with client_id/client_secret, used when
                               the env vars above are blank
  DBX_UC_CATALOG              Unity Catalog catalog name for authorization
                               scoping (default: hive_metastore, matching
                               catalog.CATALOG_NAME)

SQL warehouse config:

  DBX_SERVER_HOSTNAME          Databricks workspace hostname, e.g.
                                onetakeda-usdev-gmsgq.cloud.databricks.com
  DBX_HTTP_PATH                the SQL warehouse's HTTP Path (from its
                                connection details in the Databricks UI),
                                e.g. /sql/1.0/warehouses/<warehouse-id>
  DBX_AUTH_TYPE                "oauth" (default — U2M: opens a browser once
                                for normal SSO, caches/refreshes a token
                                locally, no static secret) or "pat" (needs
                                DBX_ACCESS_TOKEN).
  DBX_ACCESS_TOKEN              personal access token, only used when
                                DBX_AUTH_TYPE=pat.

A table whose catalog entry names a ``warehouse`` (e.g. ``dev``) always goes to
that SQL warehouse, whatever ``DBX_TRANSPORT`` says, configured by the same
variables with the name inserted: ``DBX_DEV_SERVER_HOSTNAME``,
``DBX_DEV_HTTP_PATH``, ``DBX_DEV_AUTH_TYPE``, ``DBX_DEV_ACCESS_TOKEN``. Tables
without one keep the settings above.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from central_reporting_core.dbx_connector import catalog
from central_reporting_core.dbx_connector.query_spec import Filter, QuerySpec
from central_reporting_core.secrets import load_secret_dict

LOGGER = logging.getLogger(__name__)

_TOKEN_SKEW_SECONDS = 60
_REQUEST_TIMEOUT_SECONDS = 30.0


def _transport() -> str:
    """Resolve the active transport.

    ``DBX_TRANSPORT`` wins when set to a recognized value. Otherwise, infer
    "gateway" from the legacy ``USE_DBX``/``DBX_BASE_URL`` pair for back-
    compat with configs written before ``DBX_TRANSPORT`` existed; default to
    "mock" so the app runs with zero credentials out of the box.
    """
    explicit = (os.getenv("DBX_TRANSPORT") or "").strip().lower()
    if explicit in ("mock", "gateway", "sql_warehouse"):
        return explicit
    if _truthy(os.getenv("USE_DBX")) and bool((os.getenv("DBX_BASE_URL") or "").strip()):
        return "gateway"
    return "mock"


def use_dbx() -> bool:
    """Whether a real backend (gateway or sql_warehouse) is configured, vs. mock.

    Kept for back-compat with existing callers/tests that check "is this
    real Databricks or the fixture".
    """
    return _transport() != "mock"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "t", "yes", "y", "on"}


@dataclass(frozen=True)
class _Credentials:
    client_id: str
    client_secret: str


_CREDENTIALS_CACHE: _Credentials | None = None
_CREDENTIALS_LOCK = asyncio.Lock()


async def _resolve_credentials() -> _Credentials:
    global _CREDENTIALS_CACHE  # noqa: PLW0603
    if _CREDENTIALS_CACHE is not None:
        return _CREDENTIALS_CACHE
    async with _CREDENTIALS_LOCK:
        if _CREDENTIALS_CACHE is not None:
            return _CREDENTIALS_CACHE

        client_id = (os.getenv("DBX_SP_CLIENT_ID") or "").strip()
        client_secret = (os.getenv("DBX_SP_CLIENT_SECRET") or "").strip()
        if client_id and client_secret:
            _CREDENTIALS_CACHE = _Credentials(client_id, client_secret)
            return _CREDENTIALS_CACHE

        secret_id = (os.getenv("DBX_SECRET_NAME") or "DBX_SP_CREDENTIALS").strip()
        secret = await asyncio.to_thread(load_secret_dict, secret_id)
        if not secret:
            message = (
                f"USE_DBX is enabled but DBX_SP_CLIENT_ID/DBX_SP_CLIENT_SECRET are not set "
                f"and could not be resolved from AWS Secrets Manager (secret id {secret_id!r})."
            )
            raise RuntimeError(message)
        client_id = str(secret.get("client_id") or secret.get("Service_Principal_CLIENT_ID") or "").strip()
        client_secret = str(secret.get("client_secret") or secret.get("Service_Principal_CLIENT_SECRET") or "").strip()
        if not client_id or not client_secret:
            message = f"Secret {secret_id!r} did not contain both client_id and client_secret."
            raise RuntimeError(message)
        _CREDENTIALS_CACHE = _Credentials(client_id, client_secret)
        return _CREDENTIALS_CACHE


@dataclass
class _CachedToken:
    token: str
    expires_at: float


_TOKEN_CACHE: dict[str, _CachedToken] = {}
_TOKEN_LOCK = asyncio.Lock()


def _authorization_details(tables: list[str]) -> str:
    uc_catalog = (os.getenv("DBX_UC_CATALOG") or catalog.CATALOG_NAME).strip()
    details = [
        {
            "type": "unity_catalog_permission",
            "securable_type": "table",
            "securable_object_name": f"{uc_catalog}.{table.schema}.{table.name}",
            "operation": "ReadOnlineView",
        }
        for table_name in tables
        if (table := catalog.get_table(table_name)) is not None
    ]
    return json.dumps(details)


async def _fetch_token(tables: list[str]) -> str:
    cache_key = ",".join(sorted(tables))
    now = time.monotonic()
    cached = _TOKEN_CACHE.get(cache_key)
    if cached is not None and cached.expires_at > now:
        return cached.token

    async with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached is not None and cached.expires_at > now:
            return cached.token

        token_url = (os.getenv("DBX_OAUTH_TOKEN_URL") or "").strip()
        if not token_url:
            raise RuntimeError("USE_DBX is enabled but DBX_OAUTH_TOKEN_URL is not set.")
        creds = await _resolve_credentials()

        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(
                token_url,
                auth=(creds.client_id, creds.client_secret),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "grant_type": "client_credentials",
                    "scope": "all-apis",
                    "authorization_details": _authorization_details(tables),
                },
            )
        response.raise_for_status()
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise RuntimeError("EDB OAuth token response did not contain an access_token.")
        expires_in = int(payload.get("expires_in", 3600))
        _TOKEN_CACHE[cache_key] = _CachedToken(token=token, expires_at=now + max(1, expires_in - _TOKEN_SKEW_SECONDS))
        return token


def _postgrest_filter(operator: str, value: Any) -> str:
    if operator == "in":
        joined = ",".join(str(v) for v in value)
        return f"in.({joined})"
    if operator == "is":
        return f"is.{value}"
    return f"{operator}.{value}"


def _build_url(base_url: str, spec: QuerySpec) -> str:
    params: list[tuple[str, str]] = []
    if spec.columns:
        params.append(("select", ",".join(spec.columns)))
    for f in spec.filters:
        params.append((f.column, _postgrest_filter(f.operator, f.value)))
    if spec.order_by:
        params.append(("order", f"{spec.order_by}.{'desc' if spec.order_desc else 'asc'}"))
    params.append(("limit", str(spec.limit)))

    table = catalog.get_table(spec.table)
    assert table is not None  # query_spec.validate() already enforced this
    query = str(httpx.QueryParams(params))
    return f"{base_url.rstrip('/')}/{table.name}?{query}"


async def fetch(spec: QuerySpec) -> list[dict[str, Any]]:
    """Execute a validated ``QuerySpec`` and return rows.

    Dispatches to one of three transports based on ``_transport()`` — callers
    never need to branch on which backend is active.
    """
    table = catalog.get_table(spec.table)
    if table is not None and table.warehouse is not None:
        return await _fetch_via_sql_warehouse(spec, table.warehouse)
    transport = _transport()
    if transport == "sql_warehouse":
        return await _fetch_via_sql_warehouse(spec)
    if transport == "gateway":
        return await _fetch_via_gateway(spec)

    from central_reporting_core.dbx_connector import mock_backend

    return await mock_backend.fetch(spec)


async def _fetch_via_gateway(spec: QuerySpec) -> list[dict[str, Any]]:
    base_url = (os.getenv("DBX_BASE_URL") or "").strip()
    if not base_url:
        raise RuntimeError("USE_DBX is enabled but DBX_BASE_URL is not set.")

    url = _build_url(base_url, spec)
    token = await _fetch_token([spec.table])

    async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SECONDS) as client:
        response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 401:
            # Token may have been revoked/expired early server-side; refresh once.
            _TOKEN_CACHE.pop(spec.table, None)
            token = await _fetch_token([spec.table])
            response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        payload = response.json()

    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("result"), list):
        return payload["result"]
    return []


# ---------------------------------------------------------------------------
# Direct Databricks SQL warehouse transport
# ---------------------------------------------------------------------------
#
# Identifiers (table/schema/column names) in this section come ONLY from
# catalog.py's closed allow-list — never from a raw caller-supplied string.
# query_spec.validate() has already rejected anything not in that allow-list
# before a QuerySpec reaches this module at all. Values are always bound
# parameters, never string-interpolated. This is a transport swap, not a
# change to the security boundary.

_SQL_OPERATORS = {"eq": "=", "neq": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}

_WAREHOUSE_CONNECTIONS: dict[str | None, Any] = {}
# A thread lock, not an asyncio one: the warehouse is also read from background threads.
_WAREHOUSE_LOCK = threading.Lock()


def _warehouse_env(warehouse: str | None, name: str) -> str:
    prefix = "DBX_" if warehouse is None else f"DBX_{warehouse.upper()}_"
    return (os.getenv(prefix + name) or "").strip()


def warehouse_configured(warehouse: str | None = None) -> bool:
    """Whether the named SQL warehouse (default: ``DBX_*``) has a host and HTTP path."""
    return bool(_warehouse_env(warehouse, "SERVER_HOSTNAME") and _warehouse_env(warehouse, "HTTP_PATH"))


def _quote_ident(name: str) -> str:
    """Databricks SQL uses backticks for identifiers (not double quotes) —
    required for real column names containing spaces/slashes/hashes, several
    of which already exist in catalog.py (e.g. "Owning Group")."""
    return f"`{name.replace('`', '``')}`"


def _qualified_table(spec: QuerySpec) -> str:
    table = catalog.get_table(spec.table)
    assert table is not None  # query_spec.validate() already enforced this
    uc_catalog = table.uc_catalog or (os.getenv("DBX_UC_CATALOG") or catalog.CATALOG_NAME).strip()
    return f"{_quote_ident(uc_catalog)}.{_quote_ident(table.schema)}.{_quote_ident(table.name)}"


def _sql_filter_clause(f: Filter, params: list[Any]) -> str:
    col = _quote_ident(f.column)
    if f.operator == "in":
        placeholders = ", ".join("?" for _ in f.value)
        params.extend(f.value)
        return f"{col} IN ({placeholders})"
    if f.operator == "is":
        if f.value in (None, "null"):
            return f"{col} IS NULL"
        if f.value == "not.null":
            return f"{col} IS NOT NULL"
        params.append(f.value)
        return f"{col} = ?"
    if f.operator in ("like", "ilike"):
        # The connector's own convention uses '*' as the wildcard (never SQL
        # '%') so agent-authored filters read the same across every
        # transport — translate it here.
        pattern = str(f.value).replace("*", "%")
        op = "ILIKE" if f.operator == "ilike" else "LIKE"
        params.append(pattern)
        return f"{col} {op} ?"
    params.append(f.value)
    return f"{col} {_SQL_OPERATORS[f.operator]} ?"


def _render_select(spec: QuerySpec) -> tuple[str, list[Any]]:
    table = catalog.get_table(spec.table)
    assert table is not None
    columns = spec.columns or tuple(c.name for c in table.columns)
    select_cols = ", ".join(_quote_ident(c) for c in columns)
    sql = f"SELECT {select_cols} FROM {_qualified_table(spec)}"

    params: list[Any] = []
    if spec.filters:
        clauses = [_sql_filter_clause(f, params) for f in spec.filters]
        sql += " WHERE " + " AND ".join(clauses)
    if spec.order_by:
        sql += f" ORDER BY {_quote_ident(spec.order_by)} {'DESC' if spec.order_desc else 'ASC'}"
    # `spec.limit` is always a plain int produced by query_spec._validate_limit
    # (never a raw caller string) — inlined directly rather than as a bound
    # parameter, since some Spark SQL versions don't accept a parameterized
    # LIMIT. Safe either way: there is no string interpolation of untrusted
    # input here.
    sql += f" LIMIT {int(spec.limit)}"
    return sql, params


def _open_warehouse_connection(warehouse: str | None = None) -> Any:
    from databricks import sql as dbsql

    prefix = "DBX_" if warehouse is None else f"DBX_{warehouse.upper()}_"
    server_hostname = _warehouse_env(warehouse, "SERVER_HOSTNAME")
    http_path = _warehouse_env(warehouse, "HTTP_PATH")
    if not server_hostname or not http_path:
        raise RuntimeError(f"The SQL warehouse requires {prefix}SERVER_HOSTNAME and {prefix}HTTP_PATH.")

    auth_type = (_warehouse_env(warehouse, "AUTH_TYPE") or "oauth").lower()
    kwargs: dict[str, Any] = {"server_hostname": server_hostname, "http_path": http_path}
    if auth_type == "pat":
        access_token = _warehouse_env(warehouse, "ACCESS_TOKEN")
        if not access_token:
            raise RuntimeError(f"{prefix}AUTH_TYPE=pat requires {prefix}ACCESS_TOKEN.")
        kwargs["access_token"] = access_token
    else:
        # OAuth U2M (user-to-machine): opens a browser once for normal SSO
        # login, then caches/refreshes a token locally (default
        # ~/.databricks/token-cache.json) — no static secret to manage. This
        # authenticates as whichever person is running this backend process,
        # not per end-user-of-the-app; see the module docstring.
        kwargs["auth_type"] = "databricks-oauth"
    return dbsql.connect(**kwargs)


def fetch_from_warehouse(spec: QuerySpec, warehouse: str | None = None) -> list[dict[str, Any]]:
    """Blocking read of a validated spec on a SQL warehouse, safe to call from any thread."""
    sql, params = _render_select(spec)
    with _WAREHOUSE_LOCK:
        if warehouse not in _WAREHOUSE_CONNECTIONS:
            _WAREHOUSE_CONNECTIONS[warehouse] = _open_warehouse_connection(warehouse)
        cursor = _WAREHOUSE_CONNECTIONS[warehouse].cursor()
        try:
            cursor.execute(sql, params)
            column_names = [d[0] for d in cursor.description]
            return [dict(zip(column_names, row, strict=True)) for row in cursor.fetchall()]
        finally:
            cursor.close()


async def _fetch_via_sql_warehouse(spec: QuerySpec, warehouse: str | None = None) -> list[dict[str, Any]]:
    return await asyncio.to_thread(fetch_from_warehouse, spec, warehouse)
