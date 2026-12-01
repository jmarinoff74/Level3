"""Metric-warehouse canvas sections — ref_metric / txn_metric_dtl.

Trends, forecasts, KPI cards, gauges, comparisons, posture summaries, heatmaps
and the metric/entity grids: the domain's own reads and its own widget shapes.
The chart and card assembly comes from ``framework.widgets``, and the hourly
catalogue reads go through ``framework.runtime`` rather than holding an MCP
session of their own.
"""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from typing import Any

from central_reporting_agent.framework import runtime, widgets
from central_reporting_agent.framework.sections import SectionKind
from central_reporting_core import modeling
from central_reporting_core.db import METRIQHUB_SCHEMA, use_postgres_dialect
from central_reporting_core.db import connect as db_connect, rows as db_rows

DOMAIN_ID = "metriqhub"

RANGE_CODES = {"LM", "PM", "RM", "RYTD"}

# Schema-qualified on purpose: the local-dev Lambda-bridge technique (see the
# parent takeda/CLAUDE.md's "Local DB Access" recipe) has no session-level
# search_path, so an unqualified `ref_metric`/`txn_metric_dtl` would silently
# resolve against whatever same-named table sits in the connecting role's
# default schema. Every FROM/JOIN below must use these, not bare names.
REF_METRIC = f"{METRIQHUB_SCHEMA}.ref_metric"
TXN_METRIC_DTL = f"{METRIQHUB_SCHEMA}.txn_metric_dtl"
CACHE_TABLES = (REF_METRIC, TXN_METRIC_DTL)
METRIC_QUERY_TIMEOUT_SECONDS = max(1.0, float(os.getenv("METRIC_QUERY_TIMEOUT_SECONDS", "15")))


def _connect():
    return db_connect()


async def _rows(cur) -> list[dict[str, Any]]:
    return await db_rows(cur)


def _metric_scope(alias: str = "r") -> str:
    if use_postgres_dialect():
        return f"{alias}.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'"
    return "1=1"


async def _query_metric_rows(
    sql: str,
    params: list[Any] | tuple[Any, ...] = (),
) -> list[dict[str, Any]]:
    """Bound every canvas warehouse read so one section cannot hang a turn."""
    try:
        async with asyncio.timeout(METRIC_QUERY_TIMEOUT_SECONDS):
            async with _connect() as conn:
                return await _rows(await conn.execute(sql, params))
    except TimeoutError as error:
        raise TimeoutError(f"Metric canvas query exceeded {METRIC_QUERY_TIMEOUT_SECONDS:g} seconds") from error


def _resolve_slice_filters(spec: dict[str, Any]) -> tuple[str, list[Any]]:
    sql = f" WHERE {_metric_scope('r')}"
    params: list[Any] = []
    if isinstance(spec.get("metricId"), int):
        sql += " AND r.metric_id = ?"
        params.append(spec["metricId"])
    if spec.get("metricName"):
        sql += " AND LOWER(r.metric_nm) LIKE ?"
        params.append(f"%{str(spec['metricName']).lower()}%")
    if spec.get("brand"):
        sql += " AND LOWER(r.prod_brand_nm) LIKE ?"
        params.append(f"%{str(spec['brand']).lower()}%")
    if spec.get("opu"):
        sql += " AND LOWER(r.opu_desc) LIKE ?"
        params.append(f"%{str(spec['opu']).lower()}%")
    if spec.get("site"):
        sql += " AND LOWER(r.site_nm) LIKE ?"
        params.append(f"%{str(spec['site']).lower()}%")
    if spec.get("category"):
        sql += " AND LOWER(r.metric_area_desc) LIKE ?"
        params.append(f"%{str(spec['category']).lower()}%")
    rc = spec.get("rangeCd")
    if isinstance(rc, str) and rc.upper().strip() in RANGE_CODES:
        sql += " AND r.metric_range_cd = ?"
        params.append(rc.upper().strip())
    return sql, params


async def _trend_data(spec: dict[str, Any]) -> list[dict[str, Any]]:
    where, params = _resolve_slice_filters(spec)
    extra = ""
    if spec.get("startDate"):
        extra += " AND t.metric_range_end_dt >= ?"
        params.append(spec["startDate"])
    if spec.get("endDate"):
        extra += " AND t.metric_range_end_dt <= ?"
        params.append(spec["endDate"])
    sql = (
        "SELECT t.metric_range_end_dt AS period, "
        "       AVG(t.metric_actl_num) AS actual, "
        "       AVG(t.metric_tgt_val)  AS target "
        f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id"
        f"{where} AND t.metric_actl_num IS NOT NULL{extra} "
        "GROUP  BY t.metric_range_end_dt "
        "ORDER  BY t.metric_range_end_dt"
    )
    return await _query_metric_rows(sql, params)


async def _latest_value(spec: dict[str, Any]) -> dict[str, Any] | None:
    where, params = _resolve_slice_filters(spec)
    period = spec.get("period")
    if period:
        sql = (
            "SELECT t.metric_range_end_dt AS period, "
            "       AVG(t.metric_actl_num) AS actual, "
            "       AVG(t.metric_tgt_val)  AS target, "
            "       r.metric_nm "
            f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id"
            f"{where} AND t.metric_range_end_dt = ? AND t.metric_actl_num IS NOT NULL "
            "GROUP  BY r.metric_nm, t.metric_range_end_dt "
            "ORDER  BY r.metric_nm LIMIT 1"
        )
        params = params + [period]
    else:
        # No explicit period: "latest" means the most recent reading at or
        # before endDate (and at or after startDate) when a report date
        # range is set — the "state as of this date" the report generator
        # asks for — falling back to genuinely latest when neither is set.
        extra = ""
        if spec.get("startDate"):
            extra += " AND t.metric_range_end_dt >= ?"
            params.append(spec["startDate"])
        if spec.get("endDate"):
            extra += " AND t.metric_range_end_dt <= ?"
            params.append(spec["endDate"])
        sql = (
            "SELECT t.metric_range_end_dt AS period, "
            "       AVG(t.metric_actl_num) AS actual, "
            "       AVG(t.metric_tgt_val)  AS target, "
            "       r.metric_nm "
            f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id"
            f"{where} AND t.metric_actl_num IS NOT NULL{extra} "
            "GROUP  BY r.metric_nm, t.metric_range_end_dt "
            "ORDER  BY t.metric_range_end_dt DESC, r.metric_nm LIMIT 1"
        )
    rows = await _query_metric_rows(sql, params)
    return rows[0] if rows else None


async def _compare_data(spec: dict[str, Any]) -> list[dict[str, Any]]:
    period = spec.get("period")
    items: list[dict[str, Any]] = []

    date_range = {k: spec[k] for k in ("startDate", "endDate") if spec.get(k)}

    slices = spec.get("slices")
    if isinstance(slices, list) and slices:
        for s in slices:
            if not isinstance(s, dict):
                continue
            payload = {**date_range, **s}
            if period:
                payload["period"] = period
            row = await _latest_value(payload)
            if not row:
                continue
            items.append(
                {
                    "name": s.get("label") or s.get("metricName") or row["metric_nm"],
                    "value": row["actual"],
                    "target": row.get("target"),
                    "period": row.get("period"),
                }
            )
        return items

    names = spec.get("metricNames")
    if not isinstance(names, list) or not names:
        # Auto-discover distinct metric names via any slice filters present.
        where, disc_params = _resolve_slice_filters(spec)
        disc_sql = f"SELECT DISTINCT r.metric_nm FROM {REF_METRIC} r{where} ORDER BY r.metric_nm"
        names = [row["metric_nm"] for row in await _query_metric_rows(disc_sql, disc_params)]

    for n in names:
        if not isinstance(n, str):
            continue
        payload: dict[str, Any] = {"metricName": n}
        if period:
            payload["period"] = period
        # Preserve opu/site/category/rangeCd/date-range so the point-value lookup is scoped.
        for k in ("opu", "site", "category", "rangeCd", "startDate", "endDate"):
            if spec.get(k):
                payload[k] = spec[k]
        row = await _latest_value(payload)
        if not row:
            continue
        items.append(
            {
                "name": n,
                "value": row["actual"],
                "target": row.get("target"),
                "period": row.get("period"),
            }
        )
    return items


async def _multi_trend_series(spec: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    raw_names = spec.get("metricNames")
    if isinstance(raw_names, list):
        names = [str(n).strip() for n in raw_names if isinstance(n, str) and str(n).strip()]
    else:
        names = []
    names = names[:5]
    if len(names) < 2:
        return [], []

    periods: list[str] = []
    by_name: list[tuple[str, dict[str, float | None]]] = []
    for name in names:
        payload: dict[str, Any] = {"metricName": name}
        for k in ("opu", "site", "category", "rangeCd", "startDate", "endDate"):
            if spec.get(k):
                payload[k] = spec[k]
        rows = await _trend_data(payload)
        values: dict[str, float | None] = {}
        for row in rows:
            period = row.get("period")
            if not period:
                continue
            period_s = str(period)
            if period_s not in periods:
                periods.append(period_s)
            actual = widgets.round_value(row.get("actual"))
            values[period_s] = actual if isinstance(actual, (int, float)) else None
        if any(v is not None for v in values.values()):
            by_name.append((name, values))

    periods.sort()
    normalize = spec.get("normalize") is not False
    series: list[dict[str, Any]] = []
    for idx, (name, values) in enumerate(by_name):
        raw = [values.get(period) for period in periods]
        data = widgets.indexed_values(raw) if normalize else raw
        series.append(
            {
                "type": "line",
                "name": name,
                "data": data,
                "color": widgets.SERIES_COLORS[idx % len(widgets.SERIES_COLORS)],
                "lineWidth": 2,
                "marker": {"enabled": True, "radius": 2.5},
            }
        )
    return periods, series


async def _heatmap_data(spec: dict[str, Any]) -> list[dict[str, Any]]:
    if runtime.has_mcp_tool_caller():
        return await _heatmap_data_from_catalog(spec)

    row_kind = spec.get("rowKind", "metric_nm")
    row_columns = {
        "metric_nm": "metric_nm",
        "kpi_category": "metric_area_desc",
        "opu_desc": "opu_desc",
    }
    row_kind = row_columns.get(row_kind, "metric_nm")
    where, params = _resolve_slice_filters(spec)
    period_limit = max(1, min(int(spec.get("periods") or 18), 36))
    date_extra = ""
    date_params: list[Any] = []
    if spec.get("startDate"):
        date_extra += " AND t.metric_range_end_dt >= ?"
        date_params.append(spec["startDate"])
    if spec.get("endDate"):
        date_extra += " AND t.metric_range_end_dt <= ?"
        date_params.append(spec["endDate"])
    sql = (
        "WITH scoped AS ("
        f"    SELECT r.metric_id, r.{row_kind} AS name FROM {REF_METRIC} r"
        f"{where} AND r.{row_kind} IS NOT NULL"
        "), recent_periods AS ("
        "    SELECT DISTINCT t.metric_range_end_dt AS period "
        f"    FROM scoped s JOIN {TXN_METRIC_DTL} t ON t.metric_id = s.metric_id "
        f"    WHERE t.metric_actl_num IS NOT NULL{date_extra} "
        "    ORDER BY period DESC LIMIT ?"
        ") "
        "SELECT s.name, t.metric_range_end_dt AS period, "
        "       AVG(t.metric_actl_num) AS value, AVG(t.metric_tgt_val) AS target "
        "FROM scoped s "
        f"JOIN {TXN_METRIC_DTL} t ON t.metric_id = s.metric_id "
        "JOIN recent_periods p ON p.period = t.metric_range_end_dt "
        "WHERE t.metric_actl_num IS NOT NULL "
        "GROUP BY s.name, t.metric_range_end_dt "
        "ORDER BY s.name, t.metric_range_end_dt"
    )
    return await _query_metric_rows(sql, [*params, *date_params, period_limit])


async def _catalog_snapshot() -> dict[str, Any]:
    if not runtime.has_mcp_tool_caller():
        raise RuntimeError("Metric MCP catalogue is unavailable")
    catalog = await runtime.call_mcp_tool(DOMAIN_ID, "inspect_metric_catalog", {})
    if catalog.get("status") != "ready":
        raise RuntimeError("Metric MCP catalogue is not ready")
    return catalog


def _live_metric_names(catalog: dict[str, Any], requested: str | None = None) -> list[str]:
    dimensions = catalog.get("dimensions")
    metric_rows = dimensions.get("metric_name", []) if isinstance(dimensions, dict) else []
    needle = requested.strip().lower() if isinstance(requested, str) and requested.strip() else None
    return [
        str(item["value"])
        for item in metric_rows
        if isinstance(item, dict)
        and isinstance(item.get("value"), str)
        and int(item.get("live_slices") or 0) > 0
        and (needle is None or needle in str(item["value"]).lower())
    ][:40]


async def _heatmap_data_from_catalog(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Build a bounded heatmap from targeted MCP reads for live metrics."""
    catalog = await _catalog_snapshot()
    metric_names = _live_metric_names(catalog, spec.get("metricName"))
    if not metric_names:
        return []

    async def fetch(metric_name: str) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {"metric_name": metric_name, "limit": 2000}
        mapping = {
            "opu": "opu",
            "site": "site",
            "brand": "brand",
            "rangeCd": "range_cd",
            "startDate": "start_date",
            "endDate": "end_date",
        }
        for source, target in mapping.items():
            if spec.get(source):
                filters[target] = spec[source]
        payload = await runtime.call_mcp_tool(DOMAIN_ID, "get_metric_trend", {"filters": filters})
        rows = payload.get("rows")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    fetched = await asyncio.gather(
        *(fetch(metric_name) for metric_name in metric_names),
        return_exceptions=True,
    )
    raw_rows = [row for result in fetched if isinstance(result, list) for row in result]
    category_filter = str(spec.get("category") or "").strip().lower()
    if category_filter:
        raw_rows = [row for row in raw_rows if category_filter in str(row.get("category") or "").lower()]

    row_kind = str(spec.get("rowKind") or "metric_nm")
    label_key = {
        "metric_nm": "metric_nm",
        "kpi_category": "category",
        "opu_desc": "opu",
    }.get(row_kind, "metric_nm")
    groups: dict[tuple[str, str], dict[str, list[float]]] = {}
    for row in raw_rows:
        if row.get("actual") is None or row.get("period") is None or not row.get(label_key):
            continue
        key = (str(row[label_key]), str(row["period"]))
        values = groups.setdefault(key, {"actual": [], "target": []})
        values["actual"].append(float(row["actual"]))
        if row.get("target") is not None:
            values["target"].append(float(row["target"]))

    period_limit = max(1, min(int(spec.get("periods") or 18), 36))
    keep = set(sorted({period for _, period in groups})[-period_limit:])
    return [
        {
            "name": name,
            "period": period,
            "value": sum(values["actual"]) / len(values["actual"]),
            "target": (sum(values["target"]) / len(values["target"]) if values["target"] else None),
        }
        for (name, period), values in sorted(groups.items())
        if period in keep
    ]


async def _metrics_rows(spec: dict[str, Any]) -> list[dict[str, Any]]:
    where, params = _resolve_slice_filters(spec)
    limit = int(spec.get("limit") or 500)
    limit = max(1, min(limit, 500))
    sql = (
        "SELECT r.metric_id, r.metric_nm AS metric, r.metric_range_cd AS range_cd, "
        "       r.prod_brand_nm AS brand, r.opu_desc AS opu, r.site_nm AS site, "
        "       r.metric_area_desc AS category, "
        "       COALESCE(r.site_nm, r.prod_brand_nm, r.opu_desc) AS entity, "
        "       r.metric_class_ind_desc AS entity_type, r.metric_def_desc AS definition "
        f"FROM   {REF_METRIC} r"
        f"{where} ORDER BY r.metric_nm, r.prod_brand_nm, r.opu_desc, r.site_nm "
        f"LIMIT {limit}"
    )
    return await _query_metric_rows(sql, params)


async def _entities_rows(spec: dict[str, Any]) -> list[dict[str, Any]]:
    kind = str(spec.get("entityKind") or "brand")
    mapping = {
        "brand": "prod_brand_nm",
        "site": "site_nm",
        "opu": "opu_desc",
        "category": "metric_area_desc",
        "entity_type": "metric_class_ind_desc",
        "metric": "metric_nm",
    }
    col = mapping.get(kind, "prod_brand_nm")
    limit = int(spec.get("limit") or 500)
    limit = max(1, min(limit, 500))
    sql = (
        f"SELECT {col} AS value, COUNT(*) AS metrics "
        f"FROM   {REF_METRIC} r WHERE {_metric_scope('r')} AND r.{col} IS NOT NULL "
        f"GROUP  BY {col} ORDER BY metrics DESC, value LIMIT {limit}"
    )
    return await _query_metric_rows(sql)


def _context_where(
    spec: dict[str, Any],
    metric_names: list[str] | None = None,
) -> tuple[str, list[Any]]:
    scoped = dict(spec)
    if metric_names:
        scoped.pop("metricName", None)
    where, params = _resolve_slice_filters(scoped)
    names = [n.strip().lower() for n in metric_names or [] if isinstance(n, str) and n.strip()]
    if names:
        placeholders = ", ".join("?" for _ in names)
        where += f" AND LOWER(r.metric_nm) IN ({placeholders})"
        params.extend(names)
    return where, params


async def _context_summary(spec: dict[str, Any], metric_names: list[str] | None = None) -> dict[str, Any] | None:
    where, params = _context_where(spec, metric_names)
    sql = (
        "SELECT COUNT(*) AS slices, "
        "       COUNT(DISTINCT r.metric_nm) AS metrics, "
        "       COUNT(DISTINCT r.prod_brand_nm) AS brands, "
        "       COUNT(DISTINCT r.opu_desc) AS opus, "
        "       COUNT(DISTINCT r.site_nm) AS sites, "
        "       COUNT(DISTINCT r.metric_area_desc) AS categories, "
        "       COUNT(DISTINCT COALESCE(r.site_nm, r.prod_brand_nm, r.opu_desc)) AS entities, "
        "       COUNT(DISTINCT r.metric_class_ind_desc) AS entity_types "
        f"FROM {REF_METRIC} r"
        f"{where}"
    )
    rows = await _query_metric_rows(sql, params)
    return rows[0] if rows else None


async def _context_rows(
    spec: dict[str, Any],
    metric_names: list[str] | None = None,
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    where, params = _context_where(spec, metric_names)
    limit = max(1, min(limit, 12))
    sql = (
        "SELECT r.metric_nm AS metric, "
        "       r.metric_range_cd AS range_cd, "
        "       r.prod_brand_nm AS brand, "
        "       r.opu_desc AS opu, "
        "       r.site_nm AS site, "
        "       r.metric_area_desc AS category, "
        "       COALESCE(r.site_nm, r.prod_brand_nm, r.opu_desc) AS entity, "
        "       r.metric_class_ind_desc AS entity_type "
        f"FROM {REF_METRIC} r"
        f"{where} "
        "ORDER BY r.metric_nm, r.opu_desc, r.site_nm, r.prod_brand_nm "
        f"LIMIT {limit}"
    )
    rows = await _query_metric_rows(sql, params)
    return [{k: (v if v not in (None, "") else "—") for k, v in row.items()} for row in rows]


async def _posture_rows(spec: dict[str, Any]) -> list[dict[str, Any]]:
    if runtime.has_mcp_tool_caller():
        return await _posture_rows_from_catalog(spec)

    where, params = _resolve_slice_filters(spec)
    limit = int(spec.get("limit") or 12)
    limit = max(3, min(limit, 40))
    # Bounding the LATERAL "latest" pick by the report date range gives
    # posture its own "state as of till-date" semantics, same idea as
    # _latest_value — one held date param, reused per correlated row.
    date_extra = ""
    date_params: list[Any] = []
    if spec.get("startDate"):
        date_extra += " AND t.metric_range_end_dt >= ?"
        date_params.append(spec["startDate"])
    if spec.get("endDate"):
        date_extra += " AND t.metric_range_end_dt <= ?"
        date_params.append(spec["endDate"])
    sql = (
        "SELECT r.metric_nm AS metric, "
        "       r.metric_area_desc AS category, "
        "       r.metric_range_cd AS range_cd, "
        "       MAX(latest.metric_range_end_dt) AS latest_period, "
        "       COUNT(*) AS slices, "
        "       SUM(CASE WHEN latest.metric_actl_num IS NOT NULL THEN 1 ELSE 0 END) AS actual_slices, "
        "       SUM(CASE WHEN latest.metric_tgt_val IS NOT NULL THEN 1 ELSE 0 END) AS target_slices, "
        "       AVG(latest.metric_actl_num) AS actual_avg, "
        "       AVG(latest.metric_tgt_val) AS target_avg, "
        "       AVG(CASE WHEN latest.metric_actl_num IS NOT NULL AND latest.metric_tgt_val IS NOT NULL "
        "                THEN latest.metric_actl_num - latest.metric_tgt_val ELSE NULL END) AS gap_avg, "
        "       COUNT(DISTINCT r.opu_desc) AS opus, "
        "       COUNT(DISTINCT r.site_nm) AS sites, "
        "       COUNT(DISTINCT COALESCE(r.site_nm, r.prod_brand_nm, r.opu_desc)) AS entities, "
        "       COUNT(DISTINCT r.metric_class_ind_desc) AS entity_types "
        f"FROM {REF_METRIC} r "
        "LEFT JOIN LATERAL ("
        "    SELECT t.metric_range_end_dt, t.metric_actl_num, t.metric_tgt_val "
        f"    FROM {TXN_METRIC_DTL} t WHERE t.metric_id = r.metric_id{date_extra} "
        "    ORDER BY t.metric_range_end_dt DESC LIMIT 1"
        ") latest ON TRUE "
        f"{where} "
        "GROUP BY r.metric_nm, r.metric_area_desc, r.metric_range_cd "
        "HAVING SUM(CASE WHEN latest.metric_actl_num IS NOT NULL THEN 1 ELSE 0 END) > 0 "
        "ORDER BY SUM(CASE WHEN latest.metric_actl_num IS NOT NULL THEN 1 ELSE 0 END) = 0 ASC, "
        "         ABS(COALESCE(AVG(CASE WHEN latest.metric_actl_num IS NOT NULL "
        "                                   AND latest.metric_tgt_val IS NOT NULL "
        "                              THEN latest.metric_actl_num - latest.metric_tgt_val END), 0)) DESC, "
        "         COUNT(*) DESC, metric "
        f"LIMIT {limit}"
    )
    rows = await _query_metric_rows(sql, [*date_params, *params])
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        slices = int(row.get("slices") or 0)
        actual_slices = int(row.get("actual_slices") or 0)
        target_slices = int(row.get("target_slices") or 0)
        cleaned.append(
            {
                "metric": row.get("metric") or "—",
                "category": row.get("category") or "—",
                "range_cd": row.get("range_cd") or "—",
                "latest_period": row.get("latest_period") or "—",
                "avg_actual": widgets.round_value(row.get("actual_avg")),
                "avg_target": widgets.round_value(row.get("target_avg")),
                "avg_gap": widgets.round_value(row.get("gap_avg")),
                "actual_coverage": f"{actual_slices}/{slices}",
                "target_coverage": f"{target_slices}/{slices}",
                "opus": int(row.get("opus") or 0),
                "sites": int(row.get("sites") or 0),
                "entities": int(row.get("entities") or 0),
                "entity_types": int(row.get("entity_types") or 0),
            }
        )
    return cleaned


async def _posture_rows_from_catalog(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Summarize only catalogue-proven live metrics through targeted MCP reads."""
    catalog = await _catalog_snapshot()
    metric_names = _live_metric_names(catalog, spec.get("metricName"))
    dimensions = catalog.get("dimensions")
    metric_metadata = dimensions.get("metric_name", []) if isinstance(dimensions, dict) else []
    coverage = {
        str(item["value"]): (int(item.get("slices") or 0), int(item.get("live_slices") or 0))
        for item in metric_metadata
        if isinstance(item, dict) and isinstance(item.get("value"), str)
    }

    async def fetch(metric_name: str) -> tuple[str, list[dict[str, Any]]]:
        typed_dimensions: dict[str, Any] = {"metric_name": metric_name}
        for source in ("site", "brand", "opu"):
            if spec.get(source):
                typed_dimensions[source] = spec[source]
        transaction_filters: dict[str, Any] = {
            "dimensions": typed_dimensions,
            "has_value": True,
            "include_latest_transaction": True,
            "limit": 500,
        }
        if spec.get("startDate"):
            transaction_filters["start_date"] = spec["startDate"]
        if spec.get("endDate"):
            transaction_filters["end_date"] = spec["endDate"]
        payload = await runtime.call_mcp_tool(
            DOMAIN_ID,
            "search_metric_transactions",
            {"filters": transaction_filters},
        )
        rows = payload.get("rows")
        return metric_name, ([row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else [])

    fetched = await asyncio.gather(
        *(fetch(metric_name) for metric_name in metric_names),
        return_exceptions=True,
    )
    category_filter = str(spec.get("category") or "").strip().lower()
    range_filter = str(spec.get("rangeCd") or "").strip().upper()
    summaries: list[dict[str, Any]] = []
    for result in fetched:
        if not isinstance(result, tuple):
            continue
        metric_name, rows = result
        if category_filter:
            rows = [row for row in rows if category_filter in str(row.get("category") or "").lower()]
        if range_filter:
            rows = [row for row in rows if str(row.get("metric_range_cd") or "").upper() == range_filter]
        actuals = [float(row["actual"]) for row in rows if row.get("actual") is not None]
        targets = [float(row["target"]) for row in rows if row.get("target") is not None]
        gaps = [
            float(row["actual"]) - float(row["target"])
            for row in rows
            if row.get("actual") is not None and row.get("target") is not None
        ]
        if not actuals:
            continue
        total_slices, live_slices = coverage.get(metric_name, (len(rows), len(rows)))
        categories = Counter(str(row.get("category")) for row in rows if row.get("category"))
        ranges = {str(row.get("metric_range_cd")) for row in rows if row.get("metric_range_cd")}
        periods = [str(row["period"]) for row in rows if row.get("period")]
        summaries.append(
            {
                "metric": metric_name,
                "category": categories.most_common(1)[0][0] if categories else "—",
                "range_cd": next(iter(ranges)) if len(ranges) == 1 else "Mixed",
                "latest_period": max(periods) if periods else "—",
                "avg_actual": widgets.round_value(sum(actuals) / len(actuals)),
                "avg_target": widgets.round_value(sum(targets) / len(targets)) if targets else None,
                "avg_gap": widgets.round_value(sum(gaps) / len(gaps)) if gaps else None,
                "actual_coverage": f"{live_slices}/{total_slices}",
                "target_coverage": f"{len(targets)}/{len(rows)}",
                "opus": len({row.get("opu") for row in rows if row.get("opu")}),
                "sites": len({row.get("site") for row in rows if row.get("site")}),
                "entities": len({row.get("entity") for row in rows if row.get("entity")}),
                "entity_types": len({row.get("entity_type") for row in rows if row.get("entity_type")}),
            }
        )

    summaries.sort(
        key=lambda row: (
            abs(float(row["avg_gap"])) if row.get("avg_gap") is not None else -1,
            int(str(row["actual_coverage"]).split("/", 1)[0]),
        ),
        reverse=True,
    )
    limit = max(3, min(int(spec.get("limit") or 12), 40))
    return summaries[:limit]


# ---------------------------------------------------------------------------
# Metric-warehouse section builders → widget nodes
# ---------------------------------------------------------------------------


def _multi_trend_metric_names(spec: dict[str, Any]) -> list[str]:
    raw = spec.get("metricNames")
    if not isinstance(raw, list):
        return []
    return [str(n).strip() for n in raw if isinstance(n, str) and str(n).strip()][:5]


async def _context_nodes(
    spec: dict[str, Any],
    metric_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    summary = await _context_summary(spec, metric_names)
    if not summary:
        return []
    parts: list[str] = []
    if spec.get("metricName"):
        parts.append(f"Metric: {spec['metricName']}")
    elif metric_names:
        parts.append("Metrics: " + ", ".join(metric_names[:5]))
    if spec.get("rangeCd"):
        parts.append(f"Range: {str(spec['rangeCd']).upper()}")
    if spec.get("opu"):
        parts.append(f"OPU: {spec['opu']}")
    elif summary.get("opus"):
        parts.append(widgets.plural(int(summary["opus"]), "OPU"))
    if spec.get("site"):
        parts.append(f"Site: {spec['site']}")
    elif summary.get("sites"):
        parts.append(widgets.plural(int(summary["sites"]), "site"))
    if spec.get("brand"):
        parts.append(f"Brand: {spec['brand']}")
    elif summary.get("brands"):
        parts.append(widgets.plural(int(summary["brands"]), "brand"))
    if spec.get("category"):
        parts.append(f"Category: {spec['category']}")
    elif summary.get("categories"):
        parts.append(widgets.plural(int(summary["categories"]), "category"))
    if summary.get("entities"):
        parts.append(widgets.plural(int(summary["entities"]), "entity"))
    if summary.get("entity_types"):
        parts.append(widgets.plural(int(summary["entity_types"]), "entity type"))
    if summary.get("slices"):
        parts.append(widgets.plural(int(summary["slices"]), "metric slice"))
    if not parts:
        return []
    return [{"type": "Text", "value": "Scope: " + " · ".join(parts), "muted": True}]


async def _context_table_nodes(
    spec: dict[str, Any],
    metric_names: list[str] | None = None,
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    if spec.get("showContext") is False:
        return []
    rows = await _context_rows(spec, metric_names, limit=limit)
    if not rows:
        return []
    columns = [
        {"key": "metric", "label": "Metric"},
        {"key": "range_cd", "label": "Range", "mono": True},
        {"key": "brand", "label": "Brand"},
        {"key": "opu", "label": "OPU"},
        {"key": "site", "label": "Site"},
        {"key": "category", "label": "Category"},
        {"key": "entity", "label": "Entity"},
        {"key": "entity_type", "label": "Type"},
    ]
    return [
        {"type": "Text", "value": "Slice context used by this chart", "muted": True, "size": "sm"},
        {"type": "Table", "columns": columns, "rows": rows},
    ]


def _default_range_cd(spec: dict[str, Any]) -> dict[str, Any]:
    """Default an unfiltered time-series request to RM (rolling month).

    Without a range filter, `_trend_data` pools every configured range code
    (LM/PM/RM/RYTD) for the same periods into one series — those are
    different aggregation windows, not repeat observations, so blending them
    silently produces a misleading chart (and a confused narrative, since the
    agent may separately reason about one specific range code's point count
    while the chart it built is actually a multi-range blend). Matches the
    production trending/forecasting tools, which default `metric_range_cd`
    to "RM" for exactly this reason.
    """
    rc = spec.get("rangeCd")
    if isinstance(rc, str) and rc.upper().strip() in RANGE_CODES:
        return spec
    return {**spec, "rangeCd": "RM"}


async def _build_trend(spec: dict[str, Any], *, sparkline: bool) -> dict[str, Any] | None:
    spec = _default_range_cd(spec)
    rows = await _trend_data(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="trend")

    categories = [r["period"] for r in rows]
    actuals = [widgets.round_value(r.get("actual")) for r in rows]
    targets = [widgets.round_value(r.get("target")) for r in rows]
    has_target = any(t is not None for t in targets)
    variant = (spec.get("variant") or "area").lower()
    if variant not in ("area", "line"):
        variant = "area"

    series: list[dict[str, Any]] = [
        {
            "type": variant,
            "name": "Actual",
            "data": actuals,
            "color": widgets.COLOR_MINT,
            "lineWidth": 2,
            "marker": {"enabled": not sparkline, "radius": 3},
        }
    ]
    if variant == "area":
        series[0]["fillOpacity"] = 0.18
    if has_target:
        series.append(
            {
                "type": "line",
                "name": "Target",
                "data": targets,
                "color": widgets.COLOR_MUTED,
                "dashStyle": "ShortDash",
                "lineWidth": 1.5,
                "marker": {"enabled": False},
            }
        )
    if not sparkline:
        smoothed = modeling.lowess_trend(categories, actuals)
        if smoothed is not None:
            series.append(
                {
                    "type": "line",
                    "name": "Trend (smoothed)",
                    "data": smoothed,
                    "color": "#9bb6ff",
                    "lineWidth": 2,
                    "marker": {"enabled": False},
                    "enableMouseTracking": True,
                }
            )

    options = widgets.merge(
        widgets.BASE_CHART_OPTIONS,
        {
            "chart": {"type": variant, "height": 180 if sparkline else 360},
            "xAxis": {
                **widgets.AXIS_STYLE,
                "categories": categories,
                "tickAmount": 6 if sparkline else None,
                "labels": {"style": {"color": widgets.COLOR_TEXT_SOFT}, "enabled": not sparkline},
            },
            "yAxis": {**widgets.AXIS_STYLE, "title": {"text": None}, "visible": not sparkline},
            "legend": {"enabled": not sparkline, **widgets.BASE_CHART_OPTIONS["legend"]},
            "tooltip": {**widgets.BASE_CHART_OPTIONS["tooltip"], "enabled": True},
            "plotOptions": {"series": {"animation": False}},
            "series": series,
        },
    )

    title = widgets.title_for(spec, default=spec.get("metricName"))
    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    children: list[dict[str, Any]] = [{"type": "Title", "value": title}]
    if not sparkline:
        children.extend(await _context_nodes(spec))
    children.append(chart_node)
    if not sparkline:
        children.extend(await _context_table_nodes(spec))
    return {"type": "Card", "children": children}


async def _build_forecast(spec: dict[str, Any]) -> dict[str, Any] | None:
    """Actual history + projected future points with a confidence band.

    Deliberately does not include the LOWESS smoothed-trend line that the
    plain `trend` section shows — this section is about what happens next,
    not about smoothing what already happened. Use `trend` for that.
    """
    spec = _default_range_cd(spec)
    rows = await _trend_data(spec)
    raw_periods = [r["period"] for r in rows if r.get("actual") is not None]
    raw_actuals = [widgets.round_value(r["actual"]) for r in rows if r.get("actual") is not None]
    if len(raw_actuals) < 2:
        return widgets.no_data_card(spec, kind="forecast")
    periods, actuals = modeling.regularize_monthly(raw_periods, raw_actuals)

    horizon = spec.get("horizon")
    horizon = int(horizon) if isinstance(horizon, (int, float)) else modeling.DEFAULT_HORIZON
    horizon = max(1, min(horizon, modeling.MAX_HORIZON))

    result = modeling.forecast_series(actuals, horizon=horizon)
    future = modeling.future_periods(periods, horizon)
    categories = periods + future

    actual_data: list[float | None] = [*actuals, *([None] * horizon)]
    forecast_data: list[float | None] = [*([None] * (len(actuals) - 1)), actuals[-1], *result.values]
    band_data: list[list[float] | None] = [None] * len(actuals) + [
        [lo, hi] for lo, hi in zip(result.lower, result.upper, strict=True)
    ]

    series: list[dict[str, Any]] = [
        {
            "type": "arearange",
            "name": "Forecast range",
            "data": band_data,
            "color": "#9bb6ff",
            "fillOpacity": 0.15,
            "lineWidth": 0,
            "marker": {"enabled": False},
            "zIndex": 0,
            "enableMouseTracking": True,
        },
        {
            "type": "line",
            "name": "Actual",
            "data": actual_data,
            "color": widgets.COLOR_MINT,
            "lineWidth": 2,
            "marker": {"enabled": True, "radius": 3},
            "zIndex": 1,
        },
        {
            "type": "line",
            "name": f"Forecast ({result.model})",
            "data": forecast_data,
            "color": "#9bb6ff",
            "dashStyle": "Dash",
            "lineWidth": 2,
            "marker": {"enabled": True, "radius": 3, "symbol": "diamond"},
            "zIndex": 1,
        },
    ]

    options = widgets.merge(
        widgets.BASE_CHART_OPTIONS,
        {
            "chart": {"type": "line", "height": 360},
            "xAxis": {
                **widgets.AXIS_STYLE,
                "categories": categories,
                "plotLines": [
                    {
                        "value": len(actuals) - 1,
                        "color": widgets.COLOR_LINE,
                        "width": 1,
                        "dashStyle": "ShortDot",
                        "label": {"text": "today", "style": {"color": widgets.COLOR_TEXT_SOFT, "fontSize": "10px"}},
                    }
                ],
            },
            "yAxis": {**widgets.AXIS_STYLE, "title": {"text": None}},
            "legend": {"enabled": True, **widgets.BASE_CHART_OPTIONS["legend"]},
            "tooltip": {**widgets.BASE_CHART_OPTIONS["tooltip"], "enabled": True},
            "plotOptions": {"series": {"animation": False}},
            "series": series,
        },
    )

    title = widgets.title_for(
        spec, default=f"{spec.get('metricName')} forecast" if spec.get("metricName") else "Forecast"
    )
    chart_node = {"type": "Chart", "options": options}
    children: list[dict[str, Any]] = [{"type": "Title", "value": title}]
    children.extend(await _context_nodes(spec))
    children.append(chart_node)
    children.append(
        {
            "type": "Text",
            "value": f"Model: {result.model} · {result.reason}",
            "muted": True,
        }
    )
    children.extend(await _context_table_nodes(spec))
    return {"type": "Card", "children": children}


async def _build_kpi(spec: dict[str, Any]) -> dict[str, Any]:
    latest = await _latest_value(spec)
    title = widgets.title_for(spec, default=spec.get("metricName") or "Latest value")
    if not latest:
        return widgets.no_data_card({**spec, "title": title}, kind="kpi")

    actual = widgets.round_value(latest.get("actual"))
    target = widgets.round_value(latest.get("target"))
    period = latest.get("period")
    delta_node: dict[str, Any] | None = None
    if isinstance(actual, (int, float)) and isinstance(target, (int, float)) and target:
        delta = actual - target
        tone = "positive" if delta >= 0 else "warning"
        sign = "+" if delta >= 0 else ""
        delta_node = {"type": "Badge", "tone": tone, "value": f"{sign}{widgets.round_value(delta)} vs target"}

    children: list[dict[str, Any]] = [
        {"type": "Title", "value": title},
        {"type": "Text", "value": f"{actual}", "size": "xl"},
    ]
    meta_parts: list[str] = []
    if period:
        meta_parts.append(str(period))
    if isinstance(target, (int, float)):
        meta_parts.append(f"target {target}")
    if meta_parts:
        children.append({"type": "Text", "value": " · ".join(meta_parts), "muted": True})
    if delta_node:
        children.append(delta_node)
    return {"type": "Card", "children": children}


async def _build_gauge(spec: dict[str, Any]) -> dict[str, Any] | None:
    latest = await _latest_value(spec)
    title = widgets.title_for(spec, default=spec.get("metricName"))
    if not latest:
        return widgets.no_data_card({**spec, "title": title}, kind="gauge")

    actual = widgets.round_value(latest.get("actual"))
    target = widgets.round_value(latest.get("target"))
    if not isinstance(actual, (int, float)) or not isinstance(target, (int, float)) or not target:
        # No target → render as a KPI card instead.
        return await _build_kpi(spec)

    pct = (actual / target) * 100
    tone = widgets.COLOR_MINT if actual >= target else widgets.COLOR_CORAL

    options = widgets.merge(
        widgets.BASE_CHART_OPTIONS,
        {
            "chart": {"type": "solidgauge", "height": 280, "spacing": [12, 8, 8, 8]},
            "pane": {
                "center": ["50%", "75%"],
                "size": "120%",
                "startAngle": -90,
                "endAngle": 90,
                "background": {
                    "innerRadius": "70%",
                    "outerRadius": "100%",
                    "shape": "arc",
                    "backgroundColor": widgets.COLOR_LINE,
                    "borderWidth": 0,
                },
            },
            "yAxis": {
                **widgets.AXIS_STYLE,
                "min": 0,
                "max": max(target * 1.25, actual * 1.1),
                "tickPositions": [0, target, max(target * 1.25, actual * 1.1)],
                "lineWidth": 0,
                "tickWidth": 0,
                "minorTickInterval": None,
                "labels": {"enabled": False},
                "title": {"text": None},
            },
            "plotOptions": {
                "solidgauge": {
                    "innerRadius": "70%",
                    "dataLabels": {
                        "y": -28,
                        "borderWidth": 0,
                        "useHTML": True,
                        "format": (
                            f'<div style="text-align:center;color:{widgets.COLOR_TEXT};">'
                            f'<div style="font-size:28px;font-weight:500;">{actual}</div>'
                            f'<div style="font-size:11px;color:{widgets.COLOR_TEXT_SOFT};letter-spacing:0.15em;text-transform:uppercase;">'
                            f"target {target} · {pct:.0f}%</div></div>"
                        ),
                    },
                }
            },
            "series": [{"type": "solidgauge", "name": title or "value", "data": [actual], "color": tone}],
            "tooltip": {"enabled": False},
            "legend": {"enabled": False},
        },
    )

    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            chart_node,
        ],
    }


async def _build_compare(spec: dict[str, Any]) -> dict[str, Any] | None:
    rows = await _compare_data(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="compare")

    categories = [r["name"] for r in rows]
    values = [widgets.round_value(r.get("value")) for r in rows]
    targets = [widgets.round_value(r.get("target")) for r in rows]
    has_target = any(t is not None for t in targets)

    series: list[dict[str, Any]] = [
        {
            "type": "column",
            "name": spec.get("metricName") or "Actual",
            "data": values,
            "color": widgets.COLOR_MINT,
            "borderColor": widgets.COLOR_MINT,
            "borderRadius": 4,
        }
    ]
    if has_target:
        series.append(
            {
                "type": "line",
                "name": "Target",
                "data": targets,
                "color": widgets.COLOR_MUTED,
                "dashStyle": "ShortDash",
                "lineWidth": 1.5,
                "marker": {"enabled": True, "radius": 3, "symbol": "diamond"},
            }
        )

    options = widgets.merge(
        widgets.BASE_CHART_OPTIONS,
        {
            "chart": {"type": "column", "height": 360},
            "xAxis": {**widgets.AXIS_STYLE, "categories": categories},
            "yAxis": {**widgets.AXIS_STYLE, "title": {"text": None}, "gridLineColor": widgets.COLOR_LINE},
            "plotOptions": {
                "column": {"borderWidth": 0, "pointPadding": 0.05, "groupPadding": 0.1},
                "series": {"animation": False},
            },
            "series": series,
        },
    )

    title = widgets.title_for(spec)
    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            chart_node,
        ],
    }


async def _build_multi_trend(spec: dict[str, Any]) -> dict[str, Any] | None:
    periods, series = await _multi_trend_series(spec)
    if not periods or not series:
        return widgets.no_data_card(spec, kind="multiTrend")

    indexed = spec.get("normalize") is not False
    options = widgets.merge(
        widgets.BASE_CHART_OPTIONS,
        {
            "chart": {"type": "line", "height": 380},
            "xAxis": {
                **widgets.AXIS_STYLE,
                "categories": periods,
                "tickAmount": 7,
                "labels": {"style": {"color": widgets.COLOR_TEXT_SOFT}, "rotation": -35},
            },
            "yAxis": {
                **widgets.AXIS_STYLE,
                "title": {"text": "Index, first point = 100" if indexed else None},
                "gridLineColor": widgets.COLOR_LINE,
            },
            "legend": {"enabled": True, **widgets.BASE_CHART_OPTIONS["legend"]},
            "tooltip": {
                **widgets.BASE_CHART_OPTIONS["tooltip"],
                "valueDecimals": 2,
                "pointFormat": '<span style="color:{series.color}">●</span> {series.name}: <b>{point.y}</b><br/>',
            },
            "plotOptions": {
                "series": {"animation": False, "connectNulls": False},
                "line": {"marker": {"enabled": True}},
            },
            "series": series,
        },
    )

    title = widgets.title_for(spec, default="Combined KPI trends")
    subtitle_parts: list[str] = []
    if indexed:
        subtitle_parts.append("Indexed to 100 at each metric's first available point")
    if spec.get("opu"):
        subtitle_parts.append(str(spec["opu"]))
    if spec.get("site"):
        subtitle_parts.append(str(spec["site"]))

    children: list[dict[str, Any]] = [{"type": "Title", "value": title}]
    children.extend(await _context_nodes(spec, metric_names=_multi_trend_metric_names(spec)))
    if subtitle_parts:
        children.append({"type": "Text", "value": " · ".join(subtitle_parts), "muted": True})
    children.append({"type": "Chart", "options": options})
    children.extend(await _context_table_nodes(spec, metric_names=_multi_trend_metric_names(spec), limit=8))
    return {"type": "Card", "children": children}


async def _build_posture(spec: dict[str, Any]) -> dict[str, Any] | None:
    rows = await _posture_rows(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="posture")

    total = len(rows)
    usable = sum(1 for row in rows if str(row.get("actual_coverage", "0/0")).split("/")[0] != "0")
    with_target = sum(1 for row in rows if str(row.get("target_coverage", "0/0")).split("/")[0] != "0")
    no_actual = [
        _metric_range_label(row) for row in rows if str(row.get("actual_coverage", "0/0")).split("/")[0] == "0"
    ]
    no_target = [
        _metric_range_label(row) for row in rows if str(row.get("target_coverage", "0/0")).split("/")[0] == "0"
    ]
    largest_gap = next((row for row in rows if isinstance(row.get("avg_gap"), (int, float))), None)

    bullets = [
        f"Reviewed **{total} metric/range rows** from the latest available warehouse observations.",
        f"**{usable}** have current actuals and **{with_target}** have targets populated.",
    ]
    if largest_gap:
        bullets.append(
            f"Largest average actual-vs-target gap in this view: **{largest_gap['metric']}** "
            f"({largest_gap['range_cd']}) at **{largest_gap['avg_gap']}**."
        )
    if no_actual:
        bullets.append(
            "No current actual in this view: " + ", ".join(no_actual[:5]) + ("..." if len(no_actual) > 5 else "") + "."
        )
    if no_target:
        bullets.append(
            "No target returned in this view: " + ", ".join(no_target[:5]) + ("..." if len(no_target) > 5 else "") + "."
        )

    columns = [
        {"key": "metric", "label": "Metric"},
        {"key": "category", "label": "Category"},
        {"key": "range_cd", "label": "Range", "mono": True},
        {"key": "latest_period", "label": "Latest", "mono": True},
        {"key": "avg_actual", "label": "Avg actual", "align": "right", "mono": True},
        {"key": "avg_target", "label": "Avg target", "align": "right", "mono": True},
        {"key": "avg_gap", "label": "Avg gap", "align": "right", "mono": True},
        {"key": "actual_coverage", "label": "Actuals", "mono": True},
        {"key": "target_coverage", "label": "Targets", "mono": True},
        {"key": "sites", "label": "Sites", "align": "right", "mono": True},
        {"key": "entities", "label": "Entities", "align": "right", "mono": True},
        {"key": "entity_types", "label": "Types", "align": "right", "mono": True},
    ]
    title = widgets.title_for(spec, default="Latest KPI posture")
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Markdown", "value": "\n".join(f"- {b}" for b in bullets)},
            {"type": "Table", "columns": columns, "rows": rows},
        ],
    }


def _metric_range_label(row: dict[str, Any]) -> str:
    metric = str(row.get("metric") or "metric")
    range_cd = str(row.get("range_cd") or "").strip()
    return f"{metric} ({range_cd})" if range_cd and range_cd != "—" else metric


async def _build_heatmap(spec: dict[str, Any]) -> dict[str, Any] | None:
    rows = await _heatmap_data(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="heatmap")

    # Pivot rows into (x=period, y=name, value=value) cells.
    names: list[str] = []
    periods: list[str] = []
    cells: list[list[Any]] = []
    name_idx: dict[str, int] = {}
    period_idx: dict[str, int] = {}

    for r in rows:
        name = r.get("name")
        period = r.get("period")
        if not name or not period:
            continue
        if name not in name_idx:
            name_idx[name] = len(names)
            names.append(name)
        if period not in period_idx:
            period_idx[period] = len(periods)
            periods.append(period)
        v = widgets.round_value(r.get("value"))
        cells.append([period_idx[period], name_idx[name], v])

    if not cells:
        return widgets.no_data_card(spec, kind="heatmap")

    values = [c[2] for c in cells if isinstance(c[2], (int, float))]
    vmin = min(values) if values else 0
    vmax = max(values) if values else 1

    options = widgets.merge(
        widgets.BASE_CHART_OPTIONS,
        {
            "chart": {"type": "heatmap", "height": max(280, 30 * len(names) + 80)},
            "xAxis": {
                **widgets.AXIS_STYLE,
                "categories": periods,
                "labels": {
                    "style": {"color": widgets.COLOR_TEXT_SOFT, "fontSize": "10px"},
                    "rotation": -45,
                },
            },
            "yAxis": {**widgets.AXIS_STYLE, "categories": names, "title": {"text": None}, "reversed": True},
            "colorAxis": {
                "min": vmin,
                "max": vmax,
                "stops": [[0, widgets.COLOR_CORAL], [0.5, "#222"], [1, widgets.COLOR_MINT]],
                "labels": {"style": {"color": widgets.COLOR_TEXT_SOFT}},
            },
            "legend": {
                "enabled": True,
                "align": "right",
                "layout": "vertical",
                "verticalAlign": "middle",
                **{k: v for k, v in widgets.BASE_CHART_OPTIONS["legend"].items() if k != "enabled"},
            },
            "tooltip": {
                **widgets.BASE_CHART_OPTIONS["tooltip"],
                "headerFormat": "",
                "pointFormat": "<b>{point.yCategory}</b> @ {point.xCategory}<br/>value: <b>{point.value}</b>",
            },
            "series": [
                {
                    "type": "heatmap",
                    "name": spec.get("metricName") or "value",
                    "borderWidth": 1,
                    "borderColor": "#111",
                    "data": cells,
                    "dataLabels": {"enabled": False},
                }
            ],
        },
    )

    title = widgets.title_for(spec)
    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            chart_node,
        ],
    }


async def _build_metrics(spec: dict[str, Any]) -> dict[str, Any] | None:
    rows = await _metrics_rows(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="metrics")

    columns = [
        {"key": "metric", "label": "Metric"},
        {"key": "range_cd", "label": "Range", "mono": True},
        {"key": "brand", "label": "Brand"},
        {"key": "opu", "label": "OPU"},
        {"key": "site", "label": "Site"},
        {"key": "category", "label": "Category"},
        {"key": "entity", "label": "Entity"},
        {"key": "entity_type", "label": "Type"},
    ]
    title = widgets.title_for(spec, default="Metric catalogue")
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": f"{len(rows)} slices", "muted": True},
            {"type": "Table", "columns": columns, "rows": rows},
        ],
    }


async def _build_entities(spec: dict[str, Any]) -> dict[str, Any] | None:
    rows = await _entities_rows(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="entities")

    kind = str(spec.get("entityKind") or "brand")
    pretty = {
        "brand": "Brand",
        "site": "Site",
        "opu": "OPU",
        "category": "Category",
        "entity_type": "Entity type",
        "metric": "Metric",
    }.get(kind, kind.title())

    columns = [
        {"key": "value", "label": pretty},
        {"key": "metrics", "label": "Metrics", "align": "right", "mono": True},
    ]
    title = widgets.title_for(spec, default=f"{pretty} catalogue")
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": f"{len(rows)} entries", "muted": True},
            {"type": "Table", "columns": columns, "rows": rows},
        ],
    }


def _cache_tables(_spec: dict[str, Any]) -> tuple[str, ...]:
    return CACHE_TABLES


def _kind(name: str, build) -> SectionKind:
    return SectionKind(kind=name, build=build, cache_tables=_cache_tables)


SECTION_KINDS = {
    "trend": _kind("trend", lambda spec: _build_trend(spec, sparkline=False)),
    "sparkline": _kind("sparkline", lambda spec: _build_trend(spec, sparkline=True)),
    "forecast": _kind("forecast", _build_forecast),
    "kpi": _kind("kpi", _build_kpi),
    "gauge": _kind("gauge", _build_gauge),
    "compare": _kind("compare", _build_compare),
    "multiTrend": _kind("multiTrend", _build_multi_trend),
    "posture": _kind("posture", _build_posture),
    "heatmap": _kind("heatmap", _build_heatmap),
    "metrics": _kind("metrics", _build_metrics),
    "entities": _kind("entities", _build_entities),
}


# Dashboard widget kinds this domain can preflight, and the spec fields that
# carry over into the section that re-runs the widget's query.
_LIVE_WIDGET_KINDS = frozenset(
    {"kpi", "gauge", "sparkline", "trend", "forecast", "multiTrend", "compare", "heatmap", "metrics", "entities"}
)
_WIDGET_SPEC_FIELDS = (
    "metricName",
    "metricNames",
    "opu",
    "site",
    "brand",
    "category",
    "rangeCd",
    "period",
    "horizon",
    "rowKind",
    "entityKind",
    "limit",
    "normalize",
)


def widget_to_section(widget: dict[str, Any]) -> dict[str, Any] | None:
    """Map one saved dashboard widget to the canvas section that re-runs it,
    or None when it isn't this domain's."""
    kind = widget.get("kind")
    if kind == "table":
        kind = "entities" if widget.get("tableKind") == "entities" else "metrics"
    if kind not in _LIVE_WIDGET_KINDS:
        return None
    section: dict[str, Any] = {"kind": kind}
    for name in _WIDGET_SPEC_FIELDS:
        if name in widget:
            section[name] = widget[name]
    if kind == "entities" and "entityKind" not in section:
        section["entityKind"] = "metric"
    return section
