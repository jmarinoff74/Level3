"""The one sanctioned gateway between the MAIN chat agent and
``pg_bridge_connector`` — governed, fixed-shape reads over bridge-ingested
datasets, never free SQL.

ADR-0004 originally kept the governed arbitrary-SQL connector reachable only
from the Source Bridge tracing agent. That stance is now deliberately
relaxed one notch (2026-07, user decision): once a PowerBI report has been
ingested as a live dashboard, its underlying Postgres datasets should be
chat-operable the same way metric-warehouse data is — "add a chart of days
late by brand" should work from the chat dock. What is exposed here is NOT
the connector's free-SQL surface, though: only the exact same fixed
binding shapes an ingested widget itself stores (columns / group_by +
value_expr / group_by_columns + value_exprs), validated by
``validate_scalar_aggregate`` against the table's real columns and executed
through ``execute_agent_sql``'s statement-shape validation, schema
allow-list, row caps, and audit logging. The chat agent composes bindings;
it never writes SQL statements.

``bridge/routes.py``'s ``bridge_dashboard_fetch`` (the widget live-refresh
route) delegates to the same ``run_dataset_fetch`` below, so the chat agent
and the dashboard renderer cannot drift apart in what they can express or
how it is validated.

``tools/python/check_pg_bridge_isolation.py`` still enforces that no module
outside ``central_reporting_agent.bridge`` imports ``pg_bridge_connector``
directly — outside callers (``agent_definition``'s bridge dataset tools) go
through this module's functions instead.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from central_reporting_core.db import quote_ident
from central_reporting_core.po_adherence import INCOMPLETE_BATCHES_SQL
from central_reporting_core.query_cache import query_cache
from central_reporting_core.pg_bridge_connector import (
    OUTER_ROW_ALIAS,
    execute_agent_sql,
    introspection,
    plan_lookup_joins,
    scope,
    validate_scalar_aggregate,
)

from central_reporting_agent import saved_dashboards

_BRIDGE_WIDGET_KINDS = frozenset({"bridgeTable", "bridgeChart", "bridgeCard"})

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# One widget/table query's hard row ceiling — matches the previous inline cap
# in routes.py so behavior does not change for existing dashboards.
MAX_FETCH_LIMIT = 2000


class BridgeChatSurfaceError(ValueError):
    """A governed-fetch request was rejected (bad shape, unknown column,
    disallowed schema, or the underlying query failed validation). The
    message is safe to surface verbatim to the caller — routes map it to a
    400, the chat tool returns it to the model as the tool result."""


@dataclass(frozen=True)
class DatasetFetchResult:
    columns: list[str]
    rows: list[dict[str, Any]]


# Dataset fetches sit behind the shared query cache (Redis primary, local
# LRU fallback — QUERY_CACHE_BACKEND=memory pins local). Bindings are fixed
# shapes over daily-loaded tables, so an hour of reuse is safe; a failed
# refresh keeps serving the previous rows for one more cycle. Validation
# errors are never cached — they raise straight through.
_FETCH_TTL_SECONDS = int(os.getenv("ADHERENCE_PACK_TTL_SECONDS", "3600"))


async def run_dataset_fetch_cached(**kwargs: Any) -> DatasetFetchResult:
    payload = {k: v for k, v in kwargs.items() if v is not None}
    tables = [f"{kwargs['schema_name']}.{kwargs['table']}"] if kwargs.get("schema_name") and kwargs.get("table") else []
    if kwargs.get("schema_name") == "po_adh":
        tables = sorted(set([*tables, "po_adh.ref_batch_dtl_glbl"]))

    async def _build() -> dict[str, Any]:
        result = await run_dataset_fetch(**kwargs)
        return {"columns": result.columns, "rows": result.rows}

    value = await query_cache.get_or_set(
        "bridge-dataset-fetch:v3",
        payload,
        _build,
        tables=tables,
        ttl_seconds=_FETCH_TTL_SECONDS,
        stale_grace_seconds=_FETCH_TTL_SECONDS,
    )
    return DatasetFetchResult(columns=list(value["columns"]), rows=list(value["rows"]))


async def list_bridge_datasets() -> list[dict[str, Any]]:
    """Every distinct (schema, table) any ingested bridge dashboard's live
    widgets read from, with the dashboards that use it — the chat agent's
    discovery entrypoint, so it never has to guess dataset names."""
    datasets: dict[tuple[str, str], dict[str, Any]] = {}
    for dash in await saved_dashboards.list_all_dashboards():
        widgets = (dash.get("dashboard") or {}).get("widgets") or []
        for widget in widgets:
            if widget.get("kind") not in _BRIDGE_WIDGET_KINDS:
                continue
            schema_name, table = widget.get("schema_name"), widget.get("table")
            if not schema_name or not table:
                continue
            entry = datasets.setdefault(
                (schema_name, table),
                {"schema_name": schema_name, "table": table, "dashboards": [], "widget_count": 0},
            )
            entry["widget_count"] += 1
            title = dash.get("title") or dash.get("id")
            if title not in entry["dashboards"]:
                entry["dashboards"].append(title)
    return sorted(datasets.values(), key=lambda d: (d["schema_name"], d["table"]))


async def describe_dataset(schema_name: str, table: str) -> list[dict[str, str]]:
    """Real columns (name + type) of one bridge dataset's table."""
    if not scope.is_schema_allowed(schema_name):
        raise BridgeChatSurfaceError(f"schema {schema_name!r} is outside the configured allow-list")
    try:
        columns = await introspection.describe_table(schema_name, table)
    except ValueError as error:
        raise BridgeChatSurfaceError(str(error)) from error
    return [{"name": c.name, "data_type": c.data_type} for c in columns]


def _date_filter_where_clause(
    *,
    date_column: str | None,
    date_start: str | None,
    date_end: str | None,
    allowed_columns: list[str],
) -> str:
    """See routes.py's BridgeDashboardFetchRequest for the per-widget
    date-range contract. Qualified with ``OUTER_ROW_ALIAS`` because a
    value_expr's ``lookup_value(...)`` may add a joined lookup subquery to
    the same FROM clause whose join-key column shares this column's name."""
    if not date_column:
        return ""
    if date_column not in allowed_columns:
        raise BridgeChatSurfaceError(f"date_column {date_column!r} is not a real column of this table")
    conditions: list[str] = []
    for value, op in ((date_start, ">="), (date_end, "<=")):
        if not value:
            continue
        if not _ISO_DATE_RE.match(value):
            raise BridgeChatSurfaceError(f"date filter value {value!r} must be a yyyy-mm-dd date")
        conditions.append(f"{OUTER_ROW_ALIAS}.{quote_ident(date_column)} {op} '{value}'::date")
    return f" WHERE {' AND '.join(conditions)}" if conditions else ""


def _equals_filter_conditions(
    equals: list[dict[str, Any]] | None,
    *,
    allowed_columns: list[str],
) -> list[str]:
    """Dashboard filter chips → validated WHERE conditions. Three shapes:
    a plain equality on a real column of the widget's own table, a
    SEMI-JOIN (`via`) for dimensions that live on a lookup table (brand/
    plant keyed by batch_num) — `column IN (SELECT key FROM
    via.schema.via.table WHERE target = value)` — or a PRESENCE check
    (`op`: "null"/"notnull") for derived statuses like the adherence
    report's Pending/Complete, which is event_actual_dt NULL-ness rather
    than any stored value. Identifiers are quote_ident'd, values are
    escaped literals, schemas re-checked against the allow-list; matching
    is case/whitespace-insensitive to line up with the entity lookup's
    normalized vocabulary."""
    conditions: list[str] = []
    for item in equals or []:
        column = str(item.get("column") or "").strip()
        if not column:
            continue
        if column not in allowed_columns:
            raise BridgeChatSurfaceError(f"filter column {column!r} is not a real column of this table")
        op = str(item.get("op") or "").strip().lower()
        if op:
            if op not in ("null", "notnull"):
                raise BridgeChatSurfaceError(f"filter op {op!r} must be 'null' or 'notnull'")
            column_ref = f"{OUTER_ROW_ALIAS}.{quote_ident(column)}"
            conditions.append(f"{column_ref} IS {'NOT ' if op == 'notnull' else ''}NULL")
            continue
        raw_value = item.get("value")
        value = "" if raw_value is None else str(raw_value).strip()
        if not value:
            continue
        if any(ch in value for ch in ("\n", "\r", "\x00")):
            raise BridgeChatSurfaceError("filter values must be single-line text")
        literal = "'" + value.replace("'", "''") + "'"
        column_ref = f"{OUTER_ROW_ALIAS}.{quote_ident(column)}"
        via = item.get("via")
        if isinstance(via, dict) and via:
            via_schema = str(via.get("schema") or "").strip()
            via_table = str(via.get("table") or "").strip()
            via_key = str(via.get("key") or "").strip()
            via_target = str(via.get("target") or "").strip()
            if not (via_schema and via_table and via_key and via_target):
                raise BridgeChatSurfaceError("a via filter needs schema, table, key, and target")
            if not scope.is_schema_allowed(via_schema):
                raise BridgeChatSurfaceError(f"schema {via_schema!r} is outside the configured allow-list")
            conditions.append(
                f"{column_ref} IN (SELECT {quote_ident(via_key)} "
                f"FROM {quote_ident(via_schema)}.{quote_ident(via_table)} "
                f"WHERE UPPER(TRIM(CAST({quote_ident(via_target)} AS text))) = UPPER({literal}))"
            )
        else:
            conditions.append(f"UPPER(TRIM(CAST({column_ref} AS text))) = UPPER({literal})")
    return conditions


def _order_clause(order: str) -> str:
    """``order`` is a bare column/alias name with an optional ``asc``/``desc``
    suffix (``"value desc"``) — a chart widget's "top N by value" needs the
    direction, and ``quote_ident`` alone would swallow it into one bogus
    quoted identifier. The name part still goes through ``quote_ident``; any
    other trailing token is rejected rather than interpolated."""
    parts = order.split()
    if len(parts) == 2 and parts[1].lower() in {"asc", "desc"}:
        return f"ORDER BY {quote_ident(parts[0])} {parts[1].upper()}"
    return f"ORDER BY {quote_ident(order)}"


async def run_dataset_fetch(
    *,
    schema_name: str,
    table: str,
    columns: list[str] | None = None,
    group_by: str | None = None,
    value_expr: str | None = None,
    value_alias: str = "value",
    group_by_columns: list[str] | None = None,
    value_exprs: list[dict[str, str]] | None = None,
    order: str | None = None,
    limit: int = 200,
    date_column: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    equals: list[dict[str, Any]] | None = None,
) -> DatasetFetchResult:
    """Validate and execute one governed, fixed-shape read — the single
    implementation behind BOTH the dashboard widget live-refresh route and
    the chat agent's ``query_bridge_dataset`` tool. ``value_exprs`` entries
    are ``{"alias": ..., "expr": ...}`` dicts; every expression must pass
    ``validate_scalar_aggregate`` against the table's real columns."""
    if not scope.is_schema_allowed(schema_name):
        raise BridgeChatSurfaceError(f"schema {schema_name!r} is outside the configured allow-list")

    limit = max(1, min(int(limit), MAX_FETCH_LIMIT))
    # Always aliased with the reserved OUTER_ROW_ALIAS — required for a
    # lookup_value(...) call's expanded LEFT JOIN (see plan_lookup_joins) to
    # correlate to this row rather than silently self-joining against its
    # own lookup table.
    table_ref = f"{quote_ident(schema_name)}.{quote_ident(table)} AS {OUTER_ROW_ALIAS}"

    # describe_table is only worth the round-trip when something actually
    # needs the real column list; a bare columns-only fetch with no date
    # filter skips it entirely.
    allowed_columns: list[str] = []
    if value_exprs or value_expr or date_column or equals:
        try:
            allowed_columns = [c.name for c in await introspection.describe_table(schema_name, table)]
        except ValueError as error:
            raise BridgeChatSurfaceError(str(error)) from error

    where_sql = _date_filter_where_clause(
        date_column=date_column,
        date_start=date_start,
        date_end=date_end,
        allowed_columns=allowed_columns,
    )
    equals_conditions = _equals_filter_conditions(equals, allowed_columns=allowed_columns)
    # Suppress source data-quality flags BEFORE aggregates and pagination.
    # NULL/blank statuses remain visible, matching the PO MCP policy.
    if schema_name == "po_adh" and table in {"ref_batch_dtl_glbl", "ref_po_dtl_glbl", "txn_event_dtl_glbl"}:
        equals_conditions.append(f"{OUTER_ROW_ALIAS}.batch_num NOT IN ({INCOMPLETE_BATCHES_SQL})")
    if equals_conditions:
        joined = " AND ".join(equals_conditions)
        where_sql = f"{where_sql} AND {joined}" if where_sql else f" WHERE {joined}"

    audit_session_id = f"dashboard-fetch:{schema_name}.{table}"

    if value_exprs:
        validated_sqls: list[str] = []
        aliases: list[str] = []
        for item in value_exprs:
            item_alias = str(item.get("alias") or "").strip()
            item_expr = str(item.get("expr") or "")
            if not item_alias:
                raise BridgeChatSurfaceError("every value_exprs entry needs a non-empty alias")
            validation = validate_scalar_aggregate(item_expr, allowed_columns=allowed_columns)
            if not validation.ok or validation.sql is None:
                raise BridgeChatSurfaceError(f"value_exprs[{item_alias!r}] rejected: {validation.reason}")
            validated_sqls.append(validation.sql)
            aliases.append(item_alias)
        joins, expanded_sqls = plan_lookup_joins(validated_sqls)
        value_selects = [
            f"{expanded} AS {quote_ident(alias)}" for alias, expanded in zip(aliases, expanded_sqls, strict=True)
        ]
        joined_table_ref = table_ref + "".join(f" {join.join_sql()}" for join in joins)
        # Qualified with OUTER_ROW_ALIAS — a lookup join's own deduplicated
        # subquery selects its join-key column under its real name (see
        # LookupJoin.join_sql), so an unqualified group-by column here is
        # ambiguous whenever it shares a name with that join key.
        group_cols = [f"{OUTER_ROW_ALIAS}.{quote_ident(c)}" for c in (group_by_columns or [])]
        select_list = ", ".join([*group_cols, *value_selects])
        if order:
            order_sql = _order_clause(order)
        elif group_cols:
            order_sql = f"ORDER BY {group_cols[0]}"
        else:
            order_sql = ""
        if group_cols:
            sql = (
                f"SELECT {select_list} FROM {joined_table_ref}{where_sql} "
                f"GROUP BY {', '.join(group_cols)} {order_sql} LIMIT {limit}"
            )
        else:
            sql = f"SELECT {select_list} FROM {joined_table_ref}{where_sql} {order_sql} LIMIT {limit}"
        # The structured limit is already bounded above. Do not silently
        # replace it with the lineage connector's default 200-row ceiling:
        # multi-dimensional status charts need all brand/market groups.
        result = await execute_agent_sql(sql, session_id=audit_session_id, row_cap=limit)
        if not result.ok:
            raise BridgeChatSurfaceError(result.reason or "query rejected")
        return DatasetFetchResult(columns=result.columns or [], rows=result.rows or [])

    value_sql: str | None = None
    value_joined_table_ref = table_ref
    if value_expr:
        validation = validate_scalar_aggregate(value_expr, allowed_columns=allowed_columns)
        if not validation.ok or validation.sql is None:
            raise BridgeChatSurfaceError(f"value_expr rejected: {validation.reason}")
        joins, [value_sql] = plan_lookup_joins([validation.sql])
        value_joined_table_ref = table_ref + "".join(f" {join.join_sql()}" for join in joins)

    if group_by and value_sql:
        # Qualified for the same reason as group_cols above — value_sql may
        # have added a lookup join whose deduplicated subquery selects its
        # own join-key column under its real name.
        group_ref = f"{OUTER_ROW_ALIAS}.{quote_ident(group_by)}"
        order_sql = _order_clause(order) if order else f"ORDER BY {group_ref}"
        # HAVING ... IS NOT NULL: a category whose every row got excluded by
        # the aggregate's own FILTER has nothing to plot — without this it
        # still shows up as its own empty/null bar and can fill the entire
        # LIMIT with blank bars before a single real value.
        sql = (
            f"SELECT {group_ref}, {value_sql} AS {quote_ident(value_alias)} FROM {value_joined_table_ref}{where_sql} "
            f"GROUP BY {group_ref} HAVING {value_sql} IS NOT NULL {order_sql} LIMIT {limit}"
        )
    elif columns:
        select_list = ", ".join(quote_ident(c) for c in columns)
        order_sql = _order_clause(order) if order else ""
        sql = f"SELECT {select_list} FROM {table_ref}{where_sql} {order_sql} LIMIT {limit}"
    elif value_sql:
        sql = f"SELECT {value_sql} AS {quote_ident(value_alias)} FROM {value_joined_table_ref}{where_sql} LIMIT 1"
    else:
        raise BridgeChatSurfaceError("one of columns, value_expr, value_exprs, or group_by+value_expr is required")

    result = await execute_agent_sql(sql, session_id=audit_session_id)
    if not result.ok:
        raise BridgeChatSurfaceError(result.reason or "query rejected")
    return DatasetFetchResult(columns=result.columns or [], rows=result.rows or [])
