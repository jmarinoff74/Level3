"""Databricks / EDB tables as canvas sections.

Every table, column and filter goes through
``dbx_connector.query_spec.validate`` before anything is fetched — an
unapproved table is rejected here, never silently substituted. Deferred at
runtime by ADR-0003; this package is where the code belongs, not a decision
to start it.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.framework import widgets
from central_reporting_agent.framework.sections import SectionKind


async def _run_query_spec(spec: dict[str, Any], *, columns: list[str] | None = None) -> list[dict[str, Any]] | None:
    """Validate + execute a section's table/filters. Returns None if rejected."""
    from central_reporting_core.dbx_connector import query_spec as qs
    from central_reporting_core.dbx_connector.nl_to_query import run

    raw = {
        "table": spec.get("table"),
        "columns": columns if columns is not None else spec.get("columns"),
        "filters": spec.get("filters"),
        "order": spec.get("order"),
        "limit": spec.get("limit"),
    }
    result = qs.validate(raw)
    if not result.ok or result.spec is None:
        return None
    query_result = await run(result.spec)
    return query_result.rows


async def _build_dbx_chart(spec: dict[str, Any]) -> dict[str, Any] | None:
    chart_type = str(spec.get("chartType") or "line").lower()
    if chart_type not in ("line", "bar", "pie"):
        chart_type = "line"
    x_col = spec.get("xColumn")
    y_col = spec.get("yColumn")
    series_col = spec.get("seriesColumn")

    if not x_col or not y_col:
        return widgets.no_data_card(spec, kind="dbxChart")

    rows = await _run_query_spec(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="dbxChart")

    if chart_type == "pie":
        options = widgets.pie_chart_options(rows, x_col, y_col)
    else:
        options = widgets.series_chart_options(rows, chart_type, x_col, y_col, series_col)

    title = widgets.title_for(spec, default=spec.get("table"))
    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    return {"type": "Card", "children": [{"type": "Title", "value": title}, chart_node]}


async def _build_dbx_table(spec: dict[str, Any]) -> dict[str, Any] | None:
    rows = await _run_query_spec(spec)
    if not rows:
        return widgets.no_data_card(spec, kind="dbxTable")

    column_names = spec.get("columns") or list(rows[0].keys())
    columns = [{"key": c, "label": c} for c in column_names]
    title = widgets.title_for(spec, default=spec.get("table") or "Table")
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": f"{len(rows)} rows", "muted": True},
            {"type": "Table", "columns": columns, "rows": rows},
        ],
    }


def _cache_tables(spec: dict[str, Any]) -> tuple[str, ...]:
    table = spec.get("table")
    return (table,) if isinstance(table, str) else ()


SECTION_KINDS = {
    "dbxChart": SectionKind(kind="dbxChart", build=_build_dbx_chart, cache_tables=_cache_tables),
    "dbxTable": SectionKind(kind="dbxTable", build=_build_dbx_table, cache_tables=_cache_tables),
}
