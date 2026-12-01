"""Ingested Source Bridge datasets as canvas sections.

Governed reads through ``bridge.chat_surface`` — the one sanctioned
``pg_bridge_connector`` gateway; this package must never import the connector
directly (ADR-0004, ``tools/python/check_pg_bridge_isolation.py``). These are
the same fixed binding shapes an ingested bridgeChart/bridgeTable/bridgeCard
dashboard widget stores, so a canvas section and a dashboard widget for the
same data are one promote away from each other.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.framework import widgets
from central_reporting_agent.framework.sections import SectionKind


_BRIDGE_CHART_TYPES = {"line", "bar", "column", "area", "pie"}


async def _bridge_fetch(spec: dict[str, Any], **kwargs: Any) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Run one governed bridge read; (rows, error_message). Row scoping
    (date window + dimension equals) rides on the section spec itself —
    the sanctioned alternative to date/column comparisons inside FILTER,
    which the validator rejects by design."""
    from central_reporting_agent.bridge import chat_surface

    try:
        result = await chat_surface.run_dataset_fetch(
            schema_name=str(spec.get("schema_name") or ""),
            table=str(spec.get("table") or ""),
            order=spec.get("order"),
            limit=int(spec.get("limit") or 200),
            date_column=spec.get("dateColumn") or spec.get("date_column"),
            date_start=spec.get("dateStart") or spec.get("date_start"),
            date_end=spec.get("dateEnd") or spec.get("date_end"),
            equals=spec.get("equals"),
            **kwargs,
        )
    except chat_surface.BridgeChatSurfaceError as error:
        return None, str(error)
    return result.rows, None


async def _pack_fetch(spec: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Curated adherence pack read — the client-verified Days-Late logic
    (measuring leg, calendar days, basis, tolerance) no generic binding can
    reproduce. Spec: {pack, basis?, tolerance?, filters?}."""
    from central_reporting_agent.bridge.canvas import adherence_packs

    try:
        payload = await adherence_packs.run_pack_cached(
            str(spec.get("pack") or ""),
            basis=str(spec.get("basis") or "orig"),
            tolerance=int(spec.get("tolerance") or 0),
            filters=spec.get("filters") if isinstance(spec.get("filters"), list) else None,
        )
    except (adherence_packs.UnknownPackError, RuntimeError, ValueError) as error:
        return None, str(error)
    return payload.get("rows") or [], None


def _bridge_error_card(spec: dict[str, Any], *, kind: str, message: str) -> dict[str, Any]:
    return widgets.error_card(spec, kind=kind, message=f"Bridge query rejected: {message}")


async def _build_bridge_chart(spec: dict[str, Any]) -> dict[str, Any] | None:
    chart_type = str(spec.get("chartType") or "column").lower()
    if chart_type not in _BRIDGE_CHART_TYPES:
        chart_type = "column"
    group_by = spec.get("groupBy")
    if spec.get("pack"):
        rows, error = await _pack_fetch(spec)
        if error:
            return _bridge_error_card(spec, kind="bridgeChart", message=error)
        if not rows:
            return widgets.no_data_card(spec, kind="bridgeChart")
        # Pack rows are (label, value)-shaped; the label column is whatever
        # the pack calls it (batch_num / bucket / label) — take the spec's
        # groupBy when given, else the first non-value column.
        group_by = group_by or next((c for c in rows[0] if c != "value"), "value")
    else:
        value_expr = spec.get("valueExpr")
        if not group_by or not value_expr:
            return widgets.no_data_card(spec, kind="bridgeChart")
        rows, error = await _bridge_fetch(spec, group_by=group_by, value_expr=value_expr, value_alias="value")
        if error:
            return _bridge_error_card(spec, kind="bridgeChart", message=error)
        if not rows:
            return widgets.no_data_card(spec, kind="bridgeChart")

    if chart_type == "pie":
        options = widgets.pie_chart_options(rows, group_by, "value")
    else:
        options = widgets.series_chart_options(rows, chart_type, group_by, "value", None)

    title = widgets.title_for(spec, default=spec.get("table"))
    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    return {"type": "Card", "children": [{"type": "Title", "value": title}, chart_node]}


async def _build_bridge_table(spec: dict[str, Any]) -> dict[str, Any] | None:
    group_by_columns = spec.get("groupByColumns")
    value_exprs = spec.get("valueExprs")
    if spec.get("pack"):
        rows, error = await _pack_fetch(spec)
    elif group_by_columns or value_exprs:
        rows, error = await _bridge_fetch(spec, group_by_columns=group_by_columns, value_exprs=value_exprs)
    else:
        columns_spec = spec.get("columns")
        if not columns_spec:
            return widgets.no_data_card(spec, kind="bridgeTable")
        rows, error = await _bridge_fetch(spec, columns=columns_spec)
    if error:
        return _bridge_error_card(spec, kind="bridgeTable", message=error)
    if not rows:
        return widgets.no_data_card(spec, kind="bridgeTable")

    labels = spec.get("columnLabels") or {}
    column_names = spec.get("columns") or list(rows[0].keys())
    columns = [{"key": c, "label": str(labels.get(c, c))} for c in column_names]
    title = widgets.title_for(spec, default=spec.get("table") or "Table")
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": f"{len(rows)} rows", "muted": True},
            {"type": "Table", "columns": columns, "rows": rows},
        ],
    }


async def _build_bridge_card(spec: dict[str, Any]) -> dict[str, Any] | None:
    if spec.get("pack"):
        rows, error = await _pack_fetch(spec)
    else:
        value_expr = spec.get("valueExpr")
        if not value_expr:
            return widgets.no_data_card(spec, kind="bridgeCard")
        rows, error = await _bridge_fetch({**spec, "limit": 1}, value_expr=value_expr, value_alias="value")
    if error:
        return _bridge_error_card(spec, kind="bridgeCard", message=error)
    value = rows[0].get("value") if rows else None
    if value is None:
        return widgets.no_data_card(spec, kind="bridgeCard")
    title = widgets.title_for(spec, default=spec.get("valueLabel") or spec.get("table"))
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": str(widgets.round_value(value)), "size": "xl"},
        ],
    }


def _cache_tables(spec: dict[str, Any]) -> tuple[str, ...]:
    # Bridge tables have no Kafka invalidation contract, so this is purely
    # TTL-bounded caching — the same liveness a bridge dashboard widget's 60s
    # client refresh gives, just server-side.
    schema_name, table = spec.get("schema_name"), spec.get("table")
    if isinstance(schema_name, str) and isinstance(table, str):
        return (f"{schema_name}.{table}",)
    return ()


SECTION_KINDS = {
    "bridgeChart": SectionKind(kind="bridgeChart", build=_build_bridge_chart, cache_tables=_cache_tables),
    "bridgeTable": SectionKind(kind="bridgeTable", build=_build_bridge_table, cache_tables=_cache_tables),
    "bridgeCard": SectionKind(kind="bridgeCard", build=_build_bridge_card, cache_tables=_cache_tables),
}
