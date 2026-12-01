"""TakGen MCP server.

Backed by the active metric warehouse: PostgreSQL RDS by default, with an
explicit local SQLite fallback selected through ``DATABASE_MODE=sqlite``. Exposes a clean, demo-friendly
surface for metric lookup and analysis:

    Tools
      • list_metrics             — search ref_metric (the metric catalogue)
      • get_metric_trend         — time series for one metric slice
      • get_metric_value         — single value at a single period
      • search_metric_transactions — optimized fuzzy METRIQ_HUB search
      • list_entities            — discover distinct brands / sites / etc.
      • inspect_metric_catalog   — hourly discovered names + data coverage

    Resources
      • takgen://capabilities    — what the server can do, for the agent
      • takgen://schema          — DDL + glossary, for grounding

    Prompts
      • ask_for_missing_filters  — clarification template

Run:
    uv run python -m mcp_server.metric_server

This is one of two MCP servers in this app — the other is
``mcp_server.dbx_server`` (the Databricks/EDB lab-investigation and
microbiology-QC connector). They run as separate processes on separate
ports and are both handed to the one chat agent in
``central_reporting_agent.agent_definition.build_agent()``.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv
from fastmcp import FastMCP
from pydantic import BaseModel, Field

# This runs as its own process (uv run python -m mcp_server.metric_server),
# separate from the FastAPI backend's process — it doesn't inherit that
# process's dotenv-loaded env. Without this, DATABASE_MODE (and everything
# else in .env) is invisible here and central_reporting_core.db.database_mode()
# silently falls back to its "rds" default — on a machine with no VPN path to
# RDS, that means every catalog refresh times out against a real connection
# pool instead of going through local_dev/'s Lambda bridge like the rest of
# the stack. Mirrors dbx_server.py's identical need for its own
# load_dotenv() call.
load_dotenv()

from central_reporting_core.db import connect as db_connect  # noqa: E402
from central_reporting_core.db import ensure_database_available, rows as db_rows  # noqa: E402
from central_reporting_core.db import use_postgres_dialect  # noqa: E402
from central_reporting_core.db import METRIQHUB_SCHEMA  # noqa: E402
from central_reporting_core.query_cache import consume_invalidation_events, query_cache  # noqa: E402

# Range codes carried on ref_metric.metric_range_cd.
RANGE_CODES = {"LM", "PM", "RM", "RYTD"}
# Schema-qualified on purpose: the local-dev Lambda-bridge technique (see
# the parent takeda/CLAUDE.md's "Local DB Access" recipe) has no
# session-level search_path, so an unqualified `ref_metric`/`txn_metric_dtl`
# would silently resolve against whatever same-named table happens to sit in
# the connecting role's default schema instead of the real warehouse tables.
# Every FROM/JOIN below must use these, not bare names.
REF_METRIC = f"{METRIQHUB_SCHEMA}.ref_metric"
TXN_METRIC_DTL = f"{METRIQHUB_SCHEMA}.txn_metric_dtl"
METRIC_CACHE_TABLES = (REF_METRIC, TXN_METRIC_DTL)
CATALOG_REFRESH_SECONDS = max(60, int(os.getenv("MCP_METADATA_REFRESH_SECONDS", "3600")))
CATALOG_VALUES_PER_KIND = max(10, int(os.getenv("MCP_METADATA_VALUES_PER_KIND", "200")))
_catalog_snapshot: dict[str, Any] = {
    "status": "warming",
    "refreshed_at": None,
    "refresh_seconds": CATALOG_REFRESH_SECONDS,
    "summary": {},
    "dimensions": {},
}
LOGGER = logging.getLogger(__name__)


@asynccontextmanager
async def _cache_lifespan(_: FastMCP):
    stop = asyncio.Event()
    cache_task = (
        asyncio.create_task(
            consume_invalidation_events(query_cache, stop, consumer_name="metric-mcp"),
            name="query-cache-invalidator",
        )
        if query_cache.kafka_enabled
        else None
    )
    catalog_task = asyncio.create_task(
        _refresh_catalog_loop(stop),
        name="metric-catalog-refresher",
    )
    try:
        yield {}
    finally:
        stop.set()
        catalog_task.cancel()
        with suppress(asyncio.CancelledError):
            await catalog_task
        if cache_task is not None:
            cache_task.cancel()
            with suppress(asyncio.CancelledError):
                await cache_task
        await query_cache.close()


mcp = FastMCP(
    name="takgen-metric-mcp",
    instructions=(
        "Read-only access to the TakGen metric warehouse. "
        "Always prefer the structured tools below over guessing values. "
        "Read takgen://catalog or call inspect_metric_catalog before broad or ambiguous questions. "
        "Resolve identity before fetching values: call list_metrics or list_entities "
        "first to narrow to a single metric_id when the user is ambiguous. "
        "When the user omits a required filter (period, entity), render the "
        "`ask_for_missing_filters` prompt instead of inventing one."
    ),
    lifespan=_cache_lifespan,
)


def _connect():
    return db_connect()


async def _rows(cursor: Any) -> list[dict[str, Any]]:
    return await db_rows(cursor)


async def _cached_value(namespace: str, payload: Any, build: Any) -> Any:
    return await query_cache.get_or_set(namespace, payload, build, tables=METRIC_CACHE_TABLES)


def _norm_list(value: str | list[str] | None) -> list[str]:
    """Coerce a single string OR a list into a clean lowercase list."""
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    else:
        items = list(value)
    return [v.strip() for v in items if isinstance(v, str) and v.strip()]


def _metric_scope(alias: str = "r") -> str:
    if use_postgres_dialect():
        return f"{alias}.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'"
    return "1=1"


def _entity_expression(alias: str = "r") -> str:
    if use_postgres_dialect():
        return f"{alias}.group_map_json_obj ->> 'entity'"
    return f"json_extract({alias}.group_map_json_obj, '$.entity')"


def _contains_clause(column: str, values: list[str]) -> tuple[str, list[Any]]:
    if not values:
        return "", []
    expression = f"{column} ILIKE ?" if use_postgres_dialect() else f"LOWER({column}) LIKE ?"
    parts = " OR ".join([expression] * len(values))
    params = [f"%{v.lower()}%" for v in values]
    return f"({parts})", params


# ===========================================================================
# Tool 1: list_metrics
# ===========================================================================


class ListMetricsFilters(BaseModel):
    """Filters for ``list_metrics``.

    All filters AND together. Each field accepts a single value or a list;
    each value matches case-insensitively as a substring against the
    corresponding ``ref_metric`` column. ``range_cd`` is the only exact
    enum match.
    """

    query: str | None = Field(
        None,
        description=(
            "Free-text search across metric_nm, metric_def_desc, and metric_formula. "
            "Use this for 'find KPIs about inventory' / 'what's Metric Beta?' style questions."
        ),
    )
    metric_names: str | list[str] | None = Field(
        None, description="Filter on ref_metric.metric_nm (substring, case-insensitive)."
    )
    brands: str | list[str] | None = Field(None, description="Filter on ref_metric.prod_brand_nm.")
    opus: str | list[str] | None = Field(None, description="Filter on ref_metric.opu_desc (Operating Unit).")
    sites: str | list[str] | None = Field(None, description="Filter on ref_metric.site_nm.")
    categories: str | list[str] | None = Field(
        None,
        description="Filter on ref_metric.metric_area_desc. One of: Supply Chain, Operations, Quality, People.",
    )
    entity_types: str | list[str] | None = Field(
        None,
        description="Filter on ref_metric.metric_class_ind_desc. "
        "Examples: Operating Unit, Market, Site, Product, Region.",
    )
    range_cd: str | None = Field(
        None,
        description="Exact match on metric_range_cd (one of LM, PM, RM, RYTD).",
    )
    limit: int = Field(50, ge=1, le=500, description="Max rows to return.")


@mcp.tool(
    name="list_metrics",
    description=(
        "Search and filter the KPI catalogue (ref_metric). Returns one row per "
        "metric_id with the dimensional context (brand, OPU, site, category, "
        "range_cd) the metric is sliced by. Use this to discover metric_ids "
        "before calling get_metric_trend / get_metric_value, or to scope a "
        "list-style question (e.g. 'what are our Supply Chain KPIs?')."
    ),
    tags={"takgen", "catalog", "read-only"},
)
async def list_metrics(filters: ListMetricsFilters | None = None) -> list[dict[str, Any]]:
    f = filters or ListMetricsFilters()
    cache_key_payload = f.model_dump(mode="json")

    async def build() -> list[dict[str, Any]]:
        sql = (
            "SELECT metric_id, metric_nm, metric_range_cd, prod_brand_nm AS brand, "
            "       opu_desc AS opu, site_nm AS site, metric_area_desc AS category, "
            "       metric_class_ind_desc AS entity_type, "
            "       metric_def_desc, metric_formula "
            f"FROM   {REF_METRIC} r WHERE {_metric_scope('r')}"
        )
        params: list[Any] = []

        if f.query:
            operator = "ILIKE" if use_postgres_dialect() else "LIKE"
            metric_name = "metric_nm" if use_postgres_dialect() else "LOWER(metric_nm)"
            definition = "metric_def_desc" if use_postgres_dialect() else "LOWER(metric_def_desc)"
            formula = "metric_formula" if use_postgres_dialect() else "LOWER(metric_formula)"
            sql += f" AND ({metric_name} {operator} ? OR {definition} {operator} ? OR {formula} {operator} ?)"
            q = f"%{f.query.lower()}%"
            params.extend([q, q, q])

        for col, vals in [
            ("metric_nm", _norm_list(f.metric_names)),
            ("prod_brand_nm", _norm_list(f.brands)),
            ("opu_desc", _norm_list(f.opus)),
            ("site_nm", _norm_list(f.sites)),
            ("metric_area_desc", _norm_list(f.categories)),
            ("metric_class_ind_desc", _norm_list(f.entity_types)),
        ]:
            clause, p = _contains_clause(f"r.{col}", vals)
            if clause:
                sql += f" AND {clause}"
                params.extend(p)

        if f.range_cd:
            rc = f.range_cd.upper().strip()
            if rc not in RANGE_CODES:
                raise ValueError(f"range_cd must be one of {sorted(RANGE_CODES)}, got {rc!r}")
            sql += " AND metric_range_cd = ?"
            params.append(rc)

        sql += " ORDER BY metric_nm, brand, opu, site LIMIT ?"
        params.append(int(f.limit))

        async with _connect() as conn:
            return await _rows(await conn.execute(sql, params))

    return await _cached_value("mcp:list_metrics", cache_key_payload, build)


# ===========================================================================
# Tool 2: get_metric_trend
# ===========================================================================


class TrendFilters(BaseModel):
    """Filters for ``get_metric_trend``.

    Either supply a ``metric_id`` directly (preferred — call ``list_metrics``
    first to discover it) or supply ``metric_name`` plus enough dimensional
    filters to resolve to a small set. When multiple metric_ids match, their
    series are returned interleaved and ordered by date.
    """

    metric_id: int | None = Field(None, description="Exact metric_id from ref_metric.")
    metric_name: str | None = Field(None, description="Substring match on metric_nm.")
    brand: str | None = Field(None, description="Substring match on prod_brand_nm.")
    opu: str | None = Field(None, description="Substring match on opu_desc.")
    site: str | None = Field(None, description="Substring match on site_nm.")
    range_cd: str | None = Field(None, description="One of LM, PM, RM, RYTD. Optional; narrows the match.")
    start_date: str | None = Field(None, description="ISO date lower bound on metric_range_end_dt (inclusive).")
    end_date: str | None = Field(None, description="ISO date upper bound on metric_range_end_dt (inclusive).")
    limit: int = Field(240, ge=1, le=2000, description="Cap on returned rows.")


@mcp.tool(
    name="get_metric_trend",
    description=(
        "Return the time series of actual + target values for one metric slice. "
        "Resolve the slice either by metric_id (preferred) or by metric_name + "
        "brand/opu/site/range_cd. Each row is (period, actual, target, delta_to_prev). "
        "Use this for any 'how is X trending' / chart / plot request."
    ),
    tags={"takgen", "timeseries"},
)
async def get_metric_trend(filters: TrendFilters) -> dict[str, Any]:
    return await _cached_value(
        "mcp:get_metric_trend",
        filters.model_dump(mode="json"),
        lambda: _get_metric_trend_uncached(filters),
    )


async def _get_metric_trend_uncached(filters: TrendFilters) -> dict[str, Any]:
    sql = (
        "SELECT r.metric_id, r.metric_nm, r.prod_brand_nm AS brand, "
        "       r.opu_desc AS opu, r.site_nm AS site, "
        "       r.metric_area_desc AS category, r.metric_range_cd, "
        "       t.metric_range_end_dt AS period, "
        "       t.metric_actl_num     AS actual, "
        "       t.metric_tgt_val      AS target, "
        "       t.diff_metric_actl_to_prev AS delta_to_prev "
        f"FROM   {REF_METRIC} r "
        f"JOIN   {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
        f"WHERE  {_metric_scope('r')}"
    )
    params: list[Any] = []
    if filters.metric_id is not None:
        sql += " AND r.metric_id = ?"
        params.append(int(filters.metric_id))
    if filters.metric_name:
        sql += " AND " + _contains_clause("r.metric_nm", [filters.metric_name])[0]
        params.append(f"%{filters.metric_name.lower()}%")
    if filters.brand:
        sql += " AND " + _contains_clause("r.prod_brand_nm", [filters.brand])[0]
        params.append(f"%{filters.brand.lower()}%")
    if filters.opu:
        sql += " AND " + _contains_clause("r.opu_desc", [filters.opu])[0]
        params.append(f"%{filters.opu.lower()}%")
    if filters.site:
        sql += " AND " + _contains_clause("r.site_nm", [filters.site])[0]
        params.append(f"%{filters.site.lower()}%")
    if filters.range_cd:
        rc = filters.range_cd.upper().strip()
        if rc not in RANGE_CODES:
            raise ValueError(f"range_cd must be one of {sorted(RANGE_CODES)}, got {rc!r}")
        sql += " AND r.metric_range_cd = ?"
        params.append(rc)
    if filters.start_date:
        sql += " AND t.metric_range_end_dt >= ?"
        params.append(filters.start_date)
    if filters.end_date:
        sql += " AND t.metric_range_end_dt <= ?"
        params.append(filters.end_date)

    sql += " ORDER BY t.metric_range_end_dt, r.metric_id LIMIT ?"
    params.append(int(filters.limit))

    async with _connect() as conn:
        rows = await _rows(await conn.execute(sql, params))

    # Distinct slices in the response — useful when the caller didn't pin to
    # a single metric_id. Keeps the response self-describing.
    slices: list[dict[str, Any]] = []
    seen: set[int] = set()
    for r in rows:
        mid = r["metric_id"]
        if mid in seen:
            continue
        seen.add(mid)
        slices.append(
            {
                "metric_id": mid,
                "metric_nm": r["metric_nm"],
                "brand": r["brand"],
                "opu": r["opu"],
                "site": r["site"],
                "category": r["category"],
                "range_cd": r["metric_range_cd"],
            }
        )
    return {
        "slice_count": len(slices),
        "slices": slices,
        "rows": rows,
    }


# ===========================================================================
# Tool 3: get_metric_value
# ===========================================================================


class ValueFilters(BaseModel):
    """Filters for ``get_metric_value`` — a single-period point reading."""

    metric_id: int | None = Field(None, description="Exact metric_id from ref_metric.")
    metric_name: str | None = Field(None, description="Substring match on metric_nm.")
    brand: str | None = Field(None, description="Substring match on prod_brand_nm.")
    opu: str | None = Field(None, description="Substring match on opu_desc.")
    site: str | None = Field(None, description="Substring match on site_nm.")
    range_cd: str | None = Field(None, description="One of LM, PM, RM, RYTD.")
    period: str | None = Field(
        None,
        description=(
            "ISO date (yyyy-mm-dd, typically end-of-month) to fetch. "
            "When omitted, the latest available period for the matched slice is returned."
        ),
    )


@mcp.tool(
    name="get_metric_value",
    description=(
        "Point reading of one metric at one period. If `period` is omitted, "
        "returns the latest available period for the matched slice. Use "
        "list_metrics first when the dimensional combination is ambiguous."
    ),
    tags={"takgen", "kpi"},
)
async def get_metric_value(filters: ValueFilters) -> list[dict[str, Any]]:
    return await _cached_value(
        "mcp:get_metric_value",
        filters.model_dump(mode="json"),
        lambda: _get_metric_value_uncached(filters),
    )


async def _get_metric_value_uncached(filters: ValueFilters) -> list[dict[str, Any]]:
    base = (
        "SELECT r.metric_id, r.metric_nm, r.prod_brand_nm AS brand, "
        "       r.opu_desc AS opu, r.site_nm AS site, r.metric_range_cd, "
        "       t.metric_range_end_dt AS period, "
        "       t.metric_actl_num     AS actual, "
        "       t.metric_tgt_val      AS target, "
        "       t.diff_metric_actl_to_prev AS delta_to_prev "
        f"FROM   {REF_METRIC} r "
        f"JOIN   {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
        f"WHERE  {_metric_scope('r')}"
    )
    params: list[Any] = []
    if filters.metric_id is not None:
        base += " AND r.metric_id = ?"
        params.append(int(filters.metric_id))
    if filters.metric_name:
        base += " AND " + _contains_clause("r.metric_nm", [filters.metric_name])[0]
        params.append(f"%{filters.metric_name.lower()}%")
    if filters.brand:
        base += " AND " + _contains_clause("r.prod_brand_nm", [filters.brand])[0]
        params.append(f"%{filters.brand.lower()}%")
    if filters.opu:
        base += " AND " + _contains_clause("r.opu_desc", [filters.opu])[0]
        params.append(f"%{filters.opu.lower()}%")
    if filters.site:
        base += " AND " + _contains_clause("r.site_nm", [filters.site])[0]
        params.append(f"%{filters.site.lower()}%")
    if filters.range_cd:
        rc = filters.range_cd.upper().strip()
        if rc not in RANGE_CODES:
            raise ValueError(f"range_cd must be one of {sorted(RANGE_CODES)}, got {rc!r}")
        base += " AND r.metric_range_cd = ?"
        params.append(rc)

    if filters.period:
        sql = base + " AND t.metric_range_end_dt = ? ORDER BY r.metric_id LIMIT 50"
        params.append(filters.period)
    else:
        # Latest available period per matched metric_id.
        sql = (
            base + " AND (r.metric_id, t.metric_range_end_dt) IN ("
            f"    SELECT metric_id, MAX(metric_range_end_dt) FROM {TXN_METRIC_DTL}"
            "    WHERE  metric_actl_num IS NOT NULL"
            "    GROUP  BY metric_id"
            "  ) ORDER BY r.metric_id LIMIT 50"
        )
    async with _connect() as conn:
        return await _rows(await conn.execute(sql, params))


# ===========================================================================
# Tool 4: search_metric_transactions
# ===========================================================================


class MetricSearchDimensions(BaseModel):
    """Typed fuzzy filters equivalent to PR #328's dimension search input."""

    metric_name: str | None = Field(None, description="Fuzzy metric-name filter.")
    site: str | None = Field(None, description="Fuzzy site-name filter.")
    brand: str | None = Field(None, description="Fuzzy product-brand filter.")
    opu: str | None = Field(None, description="Fuzzy operating-unit filter.")
    entity: str | None = Field(
        None,
        description="Fuzzy group_map_json_obj.entity filter.",
    )


class SearchMetricTransactionsFilters(BaseModel):
    """Optimized METRIQ_HUB search adapted from GraphQL PR #328.

    The default metric-only path never joins ``txn_metric_dtl``. Set
    ``include_latest_transaction`` only when the caller needs an actual value.
    """

    query: str | None = Field(
        None,
        description=(
            "Free-text search across metric name, site, brand, OPU, and entity. "
            "PostgreSQL uses its DEV trigram/FTS functions; SQLite uses contains matching."
        ),
    )
    dimensions: MetricSearchDimensions | None = None
    metric_ids: list[int] | None = Field(None, description="Optional exact metric IDs.")
    has_value: bool = Field(
        False,
        description="Require at least one non-null actual via a correlated EXISTS lookup.",
    )
    include_latest_transaction: bool = Field(
        False,
        description=(
            "Include only the latest matching actual/target row per metric. "
            "Leave false for the faster ref_metric-only path."
        ),
    )
    start_date: str | None = Field(None, description="Latest transaction date lower bound.")
    end_date: str | None = Field(None, description="Latest transaction date upper bound.")
    after: str | None = Field(None, description="Opaque keyset cursor from a prior response.")
    limit: int = Field(100, ge=1, le=500)
    include_total_count: bool = Field(
        False,
        description="Run a separate count only when the caller genuinely needs it.",
    )


def _encode_search_cursor(row: dict[str, Any]) -> str:
    payload = {
        "v": 1,
        "metric_id": row["metric_id"],
        "search_score": row.get("search_score"),
    }
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")


def _decode_search_cursor(value: str | None) -> dict[str, Any] | None:
    if not value:
        return None
    try:
        padded = value + "=" * (-len(value) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode())
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("v") != 1:
        return None
    return payload


def _metric_search_document(alias: str = "r") -> str:
    entity = _entity_expression(alias)
    return (
        f"COALESCE({alias}.metric_nm, '') || ' ' || "
        f"COALESCE({alias}.site_nm, '') || ' ' || "
        f"COALESCE({alias}.prod_brand_nm, '') || ' ' || "
        f"COALESCE({alias}.opu_desc, '') || ' ' || COALESCE({entity}, '')"
    )


def _build_metric_search_sql(
    filters: SearchMetricTransactionsFilters,
) -> tuple[str, list[Any], str, list[Any]]:
    """Build the metric-only candidate SQL and its optional count SQL."""
    entity = _entity_expression("r")
    search_document = _metric_search_document("r")
    select_params: list[Any] = []
    where_params: list[Any] = []
    if filters.query and filters.query.strip():
        query_text = filters.query.strip()
        if use_postgres_dialect():
            score = f"trace_rpt_collab.similarity({search_document}, ?)"
            select_params.append(query_text)
            search_clause = (
                f"(to_tsvector('simple', {search_document}) "
                "@@ websearch_to_tsquery('simple', ?) "
                f"OR {search_document} ILIKE ?)"
            )
            where_params.extend([query_text, f"%{query_text}%"])
        else:
            score = "0.0"
            search_clause = f"LOWER({search_document}) LIKE ?"
            where_params.append(f"%{query_text.lower()}%")
    else:
        score = "0.0"
        search_clause = "1=1"

    sql = (
        "SELECT r.metric_id, r.metric_nm, r.metric_range_cd, "
        "r.prod_brand_nm AS brand, r.opu_desc AS opu, r.site_nm AS site, "
        "r.metric_area_desc AS category, r.metric_class_ind_desc AS entity_type, "
        f"{entity} AS entity, {score} AS search_score "
        f"FROM {REF_METRIC} r "
        f"WHERE {_metric_scope('r')} AND {search_clause}"
    )

    if filters.metric_ids:
        placeholders = ", ".join("?" for _ in filters.metric_ids)
        sql += f" AND r.metric_id IN ({placeholders})"
        where_params.extend(int(metric_id) for metric_id in filters.metric_ids)

    dimensions = filters.dimensions
    if dimensions:
        for column, value in (
            ("r.metric_nm", dimensions.metric_name),
            ("r.site_nm", dimensions.site),
            ("r.prod_brand_nm", dimensions.brand),
            ("r.opu_desc", dimensions.opu),
            (entity, dimensions.entity),
        ):
            if value:
                clause, params = _contains_clause(column, [value])
                sql += f" AND {clause}"
                where_params.extend(params)

    if filters.has_value:
        sql += (
            " AND EXISTS ("
            f"SELECT 1 FROM {TXN_METRIC_DTL} value_txn "
            "WHERE value_txn.metric_id = r.metric_id "
            "AND value_txn.metric_actl_num IS NOT NULL)"
        )

    params = [*select_params, *where_params]
    count_sql = f"SELECT COUNT(*) AS total_count FROM ({sql}) metric_candidates"
    return sql, params, count_sql, list(params)


@mcp.tool(
    name="search_metric_transactions",
    description=(
        "Search only METRIQ_HUB metrics using the optimized split-path behavior "
        "from metric GraphQL PR #328. The default path reads ref_metric only; "
        "has_value uses EXISTS; latest transaction data is joined only when explicitly requested. "
        "Supports fuzzy free text, typed dimensions, keyset pagination, and optional counts."
    ),
    tags={"takgen", "search", "read-only", "metriq-hub"},
)
async def search_metric_transactions(
    filters: SearchMetricTransactionsFilters | None = None,
) -> dict[str, Any]:
    f = filters or SearchMetricTransactionsFilters()
    return await _cached_value(
        "mcp:search_metric_transactions",
        f.model_dump(mode="json"),
        lambda: _search_metric_transactions_uncached(f),
    )


async def _search_metric_transactions_uncached(
    filters: SearchMetricTransactionsFilters,
) -> dict[str, Any]:
    candidate_sql, params, count_sql, count_params = _build_metric_search_sql(filters)
    cursor = _decode_search_cursor(filters.after)
    paged_sql = f"SELECT * FROM ({candidate_sql}) candidates WHERE 1=1"
    paged_params = list(params)
    if cursor and cursor.get("metric_id") is not None:
        if cursor.get("search_score") is not None:
            paged_sql += " AND (search_score < ? OR (search_score = ? AND metric_id > ?))"
            paged_params.extend([cursor["search_score"], cursor["search_score"], int(cursor["metric_id"])])
        else:
            paged_sql += " AND metric_id > ?"
            paged_params.append(int(cursor["metric_id"]))
    paged_sql += " ORDER BY search_score DESC, metric_id LIMIT ?"
    paged_params.append(filters.limit + 1)

    if filters.include_latest_transaction:
        transaction_filters = [
            "latest_txn.metric_id = candidates.metric_id",
            "latest_txn.metric_actl_num IS NOT NULL",
        ]
        transaction_params: list[Any] = []
        if filters.start_date:
            transaction_filters.append("latest_txn.metric_range_end_dt >= ?")
            transaction_params.append(filters.start_date)
        if filters.end_date:
            transaction_filters.append("latest_txn.metric_range_end_dt <= ?")
            transaction_params.append(filters.end_date)
        sql = (
            "WITH candidates AS ("
            f"{paged_sql}"
            ") SELECT candidates.*, "
            "latest.period, latest.actual, latest.target, latest.delta_to_prev "
            "FROM candidates LEFT JOIN LATERAL ("
            "SELECT latest_txn.metric_range_end_dt AS period, "
            "latest_txn.metric_actl_num AS actual, "
            "latest_txn.metric_tgt_val AS target, "
            "latest_txn.diff_metric_actl_to_prev AS delta_to_prev "
            f"FROM {TXN_METRIC_DTL} latest_txn WHERE "
            + " AND ".join(transaction_filters)
            + " ORDER BY latest_txn.metric_range_end_dt DESC LIMIT 1"
            ") latest ON TRUE ORDER BY candidates.search_score DESC, candidates.metric_id"
        )
        query_params = [*paged_params, *transaction_params]
    else:
        sql = paged_sql
        query_params = paged_params

    async with _connect() as conn:
        result_rows = await _rows(await conn.execute(sql, query_params))
        total_count: int | None = None
        if filters.include_total_count:
            count_rows = await _rows(await conn.execute(count_sql, count_params))
            total_count = int(count_rows[0]["total_count"]) if count_rows else 0

    has_more = len(result_rows) > filters.limit
    result_rows = result_rows[: filters.limit]
    return {
        "scope": "METRIQ_HUB",
        "transaction_details_included": filters.include_latest_transaction,
        "rows": result_rows,
        "page_info": {
            "has_next_page": has_more,
            "end_cursor": _encode_search_cursor(result_rows[-1]) if result_rows else None,
        },
        "total_count": total_count,
    }


# ===========================================================================
# Tool 5: list_entities
# ===========================================================================

ENTITY_KINDS = {
    "metric_nm": "ref_metric.metric_nm",
    "brand": "ref_metric.prod_brand_nm",
    "opu": "ref_metric.opu_desc",
    "site": "ref_metric.site_nm",
    "category": "ref_metric.metric_area_desc",
    "entity_type": "ref_metric.metric_class_ind_desc",
    "range_cd": "ref_metric.metric_range_cd",
    "period": "txn_metric_dtl.metric_range_end_dt",
}


class EntitiesFilters(BaseModel):
    """Filters for ``list_entities`` — discovery of distinct dimensional values."""

    kind: str = Field(
        ...,
        description=(
            "Which dimension to list. One of: metric_nm, brand, opu, site, category, entity_type, range_cd, period."
        ),
    )
    query: str | None = Field(None, description="Optional substring filter on the value.")
    limit: int = Field(200, ge=1, le=2000)


@mcp.tool(
    name="list_entities",
    description=(
        "Discover distinct values for any single dimension (brands, sites, OPUs, "
        "categories, entity_types, range codes, metric names, periods). Returns "
        "one row per distinct value with its frequency. Use this when the user "
        "asks 'what brands do we have?' / 'which sites?' or to narrow the next "
        "list_metrics call."
    ),
    tags={"takgen", "discovery"},
)
async def list_entities(filters: EntitiesFilters) -> list[dict[str, Any]]:
    return await _cached_value(
        "mcp:list_entities",
        filters.model_dump(mode="json"),
        lambda: _list_entities_uncached(filters),
    )


async def _list_entities_uncached(filters: EntitiesFilters) -> list[dict[str, Any]]:
    column = ENTITY_KINDS.get(filters.kind)
    if column is None:
        raise ValueError(f"kind must be one of {sorted(ENTITY_KINDS)}, got {filters.kind!r}")
    if filters.kind == "period":
        value_expression = "t.metric_range_end_dt"
        sql = (
            f"SELECT {value_expression} AS value, COUNT(*) AS frequency "
            f"FROM {TXN_METRIC_DTL} t "
            f"JOIN {REF_METRIC} r ON r.metric_id = t.metric_id "
            f"WHERE {_metric_scope('r')} AND {value_expression} IS NOT NULL"
        )
    else:
        col = column.split(".", 1)[1]
        value_expression = f"r.{col}"
        sql = (
            f"SELECT {value_expression} AS value, COUNT(*) AS frequency "
            f"FROM {REF_METRIC} r WHERE {_metric_scope('r')} "
            f"AND {value_expression} IS NOT NULL"
        )
    params: list[Any] = []
    if filters.query:
        sql += " AND " + _contains_clause(value_expression, [filters.query])[0]
        params.append(f"%{filters.query.lower()}%")
    sql += f" GROUP BY {value_expression} ORDER BY frequency DESC, value LIMIT ?"
    params.append(int(filters.limit))
    async with _connect() as conn:
        return await _rows(await conn.execute(sql, params))


# ===========================================================================
# Background catalogue discovery
# ===========================================================================


async def _build_catalog_snapshot() -> dict[str, Any]:
    """Discover scoped dimensions and live-data coverage once per refresh cycle."""
    entity = _entity_expression("r")
    materialized = "MATERIALIZED " if use_postgres_dialect() else ""
    sql = (
        f"WITH scoped AS {materialized}("
        "SELECT r.metric_id, r.metric_nm, r.site_nm, r.prod_brand_nm, r.opu_desc, "
        f"       {entity} AS entity, r.metric_area_desc, "
        "       EXISTS ("
        f"           SELECT 1 FROM {TXN_METRIC_DTL} coverage_txn "
        "           WHERE coverage_txn.metric_id = r.metric_id "
        "             AND coverage_txn.metric_actl_num IS NOT NULL"
        "       ) AS has_data "
        f"FROM {REF_METRIC} r "
        f"WHERE {_metric_scope('r')}"
        "), dimension_values AS ("
        "SELECT 'metric_name' AS kind, metric_nm AS value, COUNT(*) AS slices, "
        "       SUM(CASE WHEN has_data THEN 1 ELSE 0 END) AS live_slices "
        "FROM scoped WHERE metric_nm IS NOT NULL GROUP BY metric_nm "
        "UNION ALL "
        "SELECT 'site', site_nm, COUNT(*), SUM(CASE WHEN has_data THEN 1 ELSE 0 END) "
        "FROM scoped WHERE site_nm IS NOT NULL GROUP BY site_nm "
        "UNION ALL "
        "SELECT 'brand', prod_brand_nm, COUNT(*), SUM(CASE WHEN has_data THEN 1 ELSE 0 END) "
        "FROM scoped WHERE prod_brand_nm IS NOT NULL GROUP BY prod_brand_nm "
        "UNION ALL "
        "SELECT 'opu', opu_desc, COUNT(*), SUM(CASE WHEN has_data THEN 1 ELSE 0 END) "
        "FROM scoped WHERE opu_desc IS NOT NULL GROUP BY opu_desc "
        "UNION ALL "
        "SELECT 'entity', entity, COUNT(*), SUM(CASE WHEN has_data THEN 1 ELSE 0 END) "
        "FROM scoped WHERE entity IS NOT NULL GROUP BY entity "
        "UNION ALL "
        "SELECT 'category', metric_area_desc, COUNT(*), "
        "       SUM(CASE WHEN has_data THEN 1 ELSE 0 END) "
        "FROM scoped WHERE metric_area_desc IS NOT NULL GROUP BY metric_area_desc"
        "), ranked AS ("
        "SELECT kind, value, slices, live_slices, "
        "       COUNT(*) OVER (PARTITION BY kind) AS distinct_values, "
        "       SUM(slices) OVER (PARTITION BY kind) AS total_slices, "
        "       SUM(live_slices) OVER (PARTITION BY kind) AS total_live_slices, "
        "       ROW_NUMBER() OVER (PARTITION BY kind ORDER BY live_slices DESC, slices DESC, value) AS rank "
        "FROM dimension_values"
        ") SELECT kind, value, slices, live_slices, distinct_values, total_slices, total_live_slices "
        "FROM ranked WHERE rank <= ? ORDER BY kind, rank"
    )
    async with _connect() as conn:
        values = await _rows(await conn.execute(sql, [CATALOG_VALUES_PER_KIND]))

    dimensions: dict[str, list[dict[str, Any]]] = {}
    dimension_summaries: dict[str, dict[str, int]] = {}
    for row in values:
        kind = str(row.pop("kind"))
        dimension_summaries.setdefault(
            kind,
            {
                "distinct_values": int(row.pop("distinct_values")),
                "total_slices": int(row.pop("total_slices")),
                "total_live_slices": int(row.pop("total_live_slices")),
            },
        )
        dimensions.setdefault(kind, []).append(row)
    metric_summary = dimension_summaries.get(
        "metric_name",
        {"distinct_values": 0, "total_slices": 0, "total_live_slices": 0},
    )
    return {
        "status": "ready",
        "scope": "METRIQ_HUB",
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
        "refresh_seconds": CATALOG_REFRESH_SECONDS,
        "summary": {
            "distinct_metrics": metric_summary["distinct_values"],
            "metric_slices": metric_summary["total_slices"],
            "live_metric_slices": metric_summary["total_live_slices"],
            "dimension_value_counts": {
                kind: summary["distinct_values"] for kind, summary in dimension_summaries.items()
            },
            "values_returned_per_kind": CATALOG_VALUES_PER_KIND,
        },
        "dimensions": dimensions,
    }


async def _refresh_catalog_loop(stop: asyncio.Event) -> None:
    global _catalog_snapshot  # noqa: PLW0603
    while not stop.is_set():
        try:
            _catalog_snapshot = await _build_catalog_snapshot()
            LOGGER.info(
                "metric catalogue refreshed: %s slices, %s live",
                _catalog_snapshot["summary"]["metric_slices"],
                _catalog_snapshot["summary"]["live_metric_slices"],
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.exception("metric catalogue refresh failed")
            if _catalog_snapshot.get("status") != "ready":
                _catalog_snapshot = {
                    **_catalog_snapshot,
                    "status": "error",
                    "error": str(exc),
                }
        try:
            await asyncio.wait_for(stop.wait(), timeout=CATALOG_REFRESH_SECONDS)
        except TimeoutError:
            continue


@mcp.tool(
    name="inspect_metric_catalog",
    description=(
        "Return the hourly background-discovered METRIQ_HUB catalogue: metric names, "
        "sites, brands, OPUs, group-map entities, categories, slice counts, and live-data coverage. "
        "Use before broad or ambiguous metric questions to see what exists and what has data."
    ),
    tags={"takgen", "catalog", "metadata", "read-only"},
)
async def inspect_metric_catalog() -> dict[str, Any]:
    return _catalog_snapshot


# ===========================================================================
# Resources
# ===========================================================================


@mcp.resource(
    uri="takgen://catalog",
    name="Live METRIQ_HUB catalogue",
    description=(
        "Hourly background snapshot of discovered metric names and dimensions, "
        "including which values have live observations."
    ),
    mime_type="application/json",
)
def catalog_resource() -> str:
    return json.dumps(_catalog_snapshot, default=str)


@mcp.resource(
    uri="takgen://capabilities",
    name="TakGen capabilities",
    description="What the TakGen MCP server can do, with concrete tool-routing hints.",
    mime_type="text/markdown",
)
def capabilities_resource() -> str:
    return """# TakGen MCP — capabilities

## What lives behind these tools

The active metric warehouse:
- `ref_metric` — metric definitions sliced by brand, operating unit, site,
  function, range code, category, and entity type.
- `txn_metric_dtl` — point-in-time actuals + targets per metric_id, by
  period-end date.

## Routing hints

| Question shape | Tool |
| --- | --- |
| "what metrics do we track for this topic?" | `list_metrics(query=...)` |
| Broad/ambiguous request or unknown spelling | `inspect_metric_catalog`, then `search_metric_transactions` |
| Fuzzy metric/site/brand/entity search | `search_metric_transactions` (metric-only by default) |
| "show me this metric across time" | `get_metric_trend(metric_name=...)` |
| "what's the latest value?" | `get_metric_value(metric_name=...)` (no period -> latest) |
| "what brands / sites / operating units do we have?" | `list_entities(kind='brand'\\|'site'\\|'opu')` |
| Missing required filter? | render `ask_for_missing_filters` |

Always resolve to a metric_id before plotting whenever the user's slice
description could match more than one row in `ref_metric`. Discover names from
the tools; do not rely on committed examples. All tools are scoped to
`group_map_json_obj.app_desc = METRIQ_HUB` in RDS mode.
"""


@mcp.resource(
    uri="takgen://schema",
    name="TakGen schema & glossary",
    description="Schema for the two warehouse tables plus a short domain glossary.",
    mime_type="text/markdown",
)
def schema_resource() -> str:
    return """# TakGen — schema & glossary

## ref_metric

| Column | Notes |
| --- | --- |
| `metric_id` | PK |
| `metric_nm` | Metric name |
| `metric_range_cd` | one of **LM**, **PM**, **RM**, **RYTD** — last-month, prior-month, rolling-month, rolling-YTD |
| `prod_brand_nm` | Brand or product label, when available |
| `opu_desc` | Operating unit label, when available |
| `site_nm` | Site or region label, when available |
| `metric_area_desc` | Metric category |
| `metric_class_ind_desc` | Entity type |
| `metric_formula` | Free text — the calculation |
| `metric_def_desc` | Business definition |
| `group_map_json_obj` | Raw grouping JSON (kept for fidelity) |

## txn_metric_dtl

| Column | Notes |
| --- | --- |
| `metric_id` | FK → ref_metric |
| `metric_range_end_dt` | period-end ISO date |
| `metric_actl_num` | actual value (NULL when not collected) |
| `metric_tgt_val` | target, when available |
| `diff_metric_actl_to_prev` | period-over-period delta |

## Glossary

- **LM/PM/RM/RYTD** — Last Month / Prior Month / Rolling 12-Month / Rolling YTD.
- **OPU** — Operating unit.
- Use `list_entities` to discover environment-specific glossary values.
"""


# ===========================================================================
# Prompt
# ===========================================================================


@mcp.prompt(
    name="ask_for_missing_filters",
    description=(
        "Render a clarification message when a required filter (period, brand, "
        "OPU, site) is missing from a metric query. Use instead of guessing."
    ),
    tags={"clarification"},
)
def ask_for_missing_filters(metric_name: str, missing: list[str]) -> str:
    pretty = ", ".join(missing)
    return (
        f"To pull **{metric_name}** I still need: **{pretty}**. "
        "For example: which brand, OPU, or site? And which period "
        "(yyyy-mm-dd, end of month) or range code (LM, PM, RM, RYTD)?"
    )


# ===========================================================================
# Entry point
# ===========================================================================


def main() -> None:
    import os

    # MCP_METRIC_* is preferred; falls back to the legacy single-server
    # MCP_HOST/MCP_PORT/MCP_PATH names so existing single-server .env files
    # keep working unchanged.
    host = os.getenv("MCP_METRIC_HOST") or os.getenv("MCP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_METRIC_PORT") or os.getenv("MCP_PORT", "8001"))
    path = os.getenv("MCP_METRIC_PATH") or os.getenv("MCP_PATH", "/mcp")
    ensure_database_available()
    mcp.run(transport="http", host=host, port=port, path=path)


if __name__ == "__main__":
    main()
