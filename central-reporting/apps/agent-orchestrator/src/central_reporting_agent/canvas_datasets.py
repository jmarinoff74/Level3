"""Canvas sections backed by any domain's ``DatasetProvider``.

``dataChart`` / ``dataTable`` / ``dataCard`` take a domain id and a
``QuerySpec`` instead of source-specific keys, so a domain earns working
canvas widgets by answering one query contract — no Canvas code per source.
The source-specific kinds (``trend``, ``dbxChart``, ``bridgeChart``, …) keep
working unchanged; this is the path a new domain takes.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from central_reporting_agent.framework import registry, sections
from central_reporting_agent.framework import widgets
from central_reporting_agent.framework.datasets import QuerySpec, QuerySpecError, ResultSet
from central_reporting_agent.canvas_matrix import heatmap_options, validate_cells

LOGGER = logging.getLogger(__name__)

CHART_TYPES = frozenset({"line", "area", "bar", "column", "pie", "scatter", "heatmap"})


def _apply_colors(options: dict[str, Any], spec: dict[str, Any]) -> None:
    """Persisted presentation fields, never arbitrary Highcharts option merging."""
    def checked(value: Any) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value):
            raise ValueError("Chart colors must be hex values such as #2563EB.")
        return value

    color = checked(spec["color"]) if spec.get("color") is not None else None
    colors = spec.get("colors")
    by_name = spec.get("seriesColors")
    if colors is not None:
        if not isinstance(colors, list) or not 1 <= len(colors) <= 20:
            raise ValueError("colors must contain 1–20 hex colors.")
        colors = [checked(value) for value in colors]
    if by_name is not None:
        if not isinstance(by_name, dict) or len(by_name) > 20:
            raise ValueError("seriesColors must map series names to hex colors.")
        by_name = {str(name): checked(value) for name, value in by_name.items()}
    if (color or colors or by_name) and options.get("chart", {}).get("type") == "heatmap":
        raise ValueError("Use colorScale, colorMin and colorMax for heatmaps; series colors apply to other charts.")
    for index, series in enumerate(options.get("series", [])):
        chosen = (by_name or {}).get(series.get("name")) or (colors[index % len(colors)] if colors else color)
        if chosen:
            series["color"] = chosen
            series["custom"] = {**series.get("custom", {}), "userColor": True}


async def _resolve(spec: dict[str, Any]) -> tuple[ResultSet | None, str | None]:
    """Run the section's query against its domain, or explain what's missing."""
    domain_id = spec.get("domain")
    if not isinstance(domain_id, str) or not domain_id:
        return None, "This section needs a 'domain'."
    provider = registry.dataset_provider(domain_id)
    if provider is None:
        known = ", ".join(sorted(d.id for d in registry.domains())) or "none"
        return None, f"Domain '{domain_id}' can't be queried directly (available: {known})."
    try:
        query = QuerySpec.from_dict(spec.get("query") or {})
    except QuerySpecError as error:
        return None, str(error)
    try:
        return await provider.query(query), None
    except Exception as error:  # noqa: BLE001 — surfaced on the card, not raised at the user
        LOGGER.warning("dataset query failed for domain %s", domain_id, exc_info=True)
        return None, f"Query failed: {error}"


def cache_tables(spec: dict[str, Any]) -> tuple[str, ...]:
    domain_id = spec.get("domain")
    provider = registry.dataset_provider(domain_id) if isinstance(domain_id, str) else None
    if provider is None:
        return ()
    try:
        return tuple(provider.cache_tables(QuerySpec.from_dict(spec.get("query") or {})))
    except Exception:  # noqa: BLE001 — caching must never break a render
        return ()


async def build_chart(spec: dict[str, Any]) -> dict[str, Any] | None:
    result, error = await _resolve(spec)
    if error or result is None:
        return widgets.error_card(spec, kind="dataChart", message=error or "No result.")
    rows = [dict(row) for row in result.rows]
    if not rows:
        return widgets.no_data_card(spec, kind="dataChart")

    chart_type = str(spec.get("chartType") or "column").lower()
    if chart_type not in CHART_TYPES:
        chart_type = "column"
    names = result.column_names
    x_column = spec.get("x") if isinstance(spec.get("x"), str) else (names[0] if names else None)
    y_column = spec.get("y") if isinstance(spec.get("y"), str) else next((n for n in names if n != x_column), None)
    if not x_column or not y_column:
        return widgets.no_data_card(spec, kind="dataChart")
    # An x/y naming a column the query never returned used to plot nothing at
    # all — a blank chart reads as "no data" when the data is right there.
    missing = [axis for axis, column in (("x", x_column), ("y", y_column)) if column not in names]
    if missing:
        return widgets.error_card(
            spec,
            kind="dataChart",
            message=(
                f"{' and '.join(missing)} names a column this query does not return "
                f"({', '.join(repr(spec.get(axis)) for axis in missing)}). "
                f"Available columns: {', '.join(names)}."
            ),
        )

    series_column = spec.get("series")
    value_column = spec.get("value")
    value_columns = spec.get("values")
    try:
        if value_columns is not None:
            if (chart_type not in {"line", "area", "bar", "column"} or series_column is not None
                    or not isinstance(value_columns, list) or not 1 <= len(value_columns) <= 10
                    or any(not isinstance(column, str) or column not in names for column in value_columns)):
                raise ValueError("'values' must name 1–10 returned numeric columns on a line, area, bar or column chart, without 'series'.")
            series = []
            options = None
            for index, column in enumerate(value_columns):
                validate_cells(rows, x_column, x_column, column)
                one = widgets.series_chart_options(rows, chart_type, x_column, column, None)
                if options is None:
                    options = one
                series.append({**one["series"][0], "color": widgets.SERIES_COLORS[index % len(widgets.SERIES_COLORS)]})
            assert options is not None
            options["series"] = series
            options["legend"]["enabled"] = True
        elif chart_type == "heatmap":
            if not isinstance(value_column, str) or value_column not in names:
                raise ValueError("Heatmaps need a numeric 'value' column returned by the query.")
            options = heatmap_options(rows, x_column, y_column, value_column, spec)
        elif series_column is not None:
            if not isinstance(series_column, str) or series_column not in names:
                raise ValueError("'series' must name a returned query column.")
            if chart_type not in {"line", "area", "bar", "column"}:
                raise ValueError("Grouped series support line, area, bar or column charts.")
            validate_cells(rows, x_column, series_column, y_column)
            options = widgets.series_chart_options(rows, chart_type, x_column, y_column, series_column)
            stacking = spec.get("stacking")
            if stacking is not None:
                if not isinstance(stacking, str) or stacking not in {"normal", "percent"} or chart_type not in {"bar", "column", "area"}:
                    raise ValueError("stacking must be normal or percent on a bar, column or area chart.")
                options["plotOptions"]["series"]["stacking"] = stacking
            if all(row[y_column] is None or row[y_column] >= 0 for row in rows):
                options["yAxis"]["min"] = 0
        elif chart_type == "pie":
            options = widgets.pie_chart_options(rows, x_column, y_column)
        else:
            if spec.get("stacking") is not None:
                raise ValueError("Stacked charts need a 'series' dimension.")
            options = widgets.series_chart_options(rows, chart_type, x_column, y_column, None)
        _apply_colors(options, spec)
    except ValueError as error:
        return widgets.error_card(spec, kind="dataChart", message=str(error))

    title = widgets.title_for(spec, default=result.meta.get("label") or spec.get("query", {}).get("dataset"))
    chart_node = {"type": "Chart", "options": options}
    if not title:
        return chart_node
    return {"type": "Card", "children": [{"type": "Title", "value": title}, chart_node]}


async def build_table(spec: dict[str, Any]) -> dict[str, Any] | None:
    result, error = await _resolve(spec)
    if error or result is None:
        return widgets.error_card(spec, kind="dataTable", message=error or "No result.")
    rows = [dict(row) for row in result.rows]
    if not rows:
        return widgets.no_data_card(spec, kind="dataTable")

    labels = spec.get("columnLabels") or {}
    columns = [
        {"key": column.name, "label": str(labels.get(column.name, column.label or column.name))}
        for column in result.columns
    ] or [{"key": name, "label": str(labels.get(name, name))} for name in rows[0]]
    title = widgets.title_for(spec, default=result.meta.get("label") or spec.get("query", {}).get("dataset") or "Table")
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": f"{len(rows)} rows", "muted": True},
            {"type": "Table", "columns": columns, "rows": rows},
        ],
    }


async def build_card(spec: dict[str, Any]) -> dict[str, Any] | None:
    result, error = await _resolve(spec)
    if error or result is None:
        return widgets.error_card(spec, kind="dataCard", message=error or "No result.")
    rows = [dict(row) for row in result.rows]
    value_column = spec.get("value") if isinstance(spec.get("value"), str) else None
    value = None
    if rows:
        row = rows[0]
        value = row.get(value_column) if value_column else next(iter(row.values()), None)
    if value is None:
        return widgets.no_data_card(spec, kind="dataCard")
    title = widgets.title_for(spec, default=spec.get("valueLabel") or result.meta.get("label"))
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": str(widgets.round_value(value)), "size": "xl"},
        ],
    }


async def build_action(spec: dict[str, Any]) -> dict[str, Any] | None:
    """A card offering an action the reader can take from the canvas.

    The action never performs anything: clicking hands the work back to the
    assistant, which drafts and stops for approval. Keeping that gate on the
    surface rather than in the narration is the point — a regulated reader has
    to be able to see where the human still decides.
    """
    label = str(spec.get("label") or "").strip()
    if not label:
        return widgets.error_card(spec, kind="actionCard", message="This section needs a 'label'.")
    children: list[dict[str, Any]] = []
    title = widgets.title_for(spec, default=None)
    if title:
        children.append({"type": "Title", "value": title})
    body = spec.get("body")
    if isinstance(body, str) and body.strip():
        children.append({"type": "Text", "value": body.strip(), "muted": True})
    children.append(
        {
            "type": "Action",
            "label": label,
            "prompt": str(spec.get("prompt") or "") or None,
            "note": str(spec.get("note") or "") or None,
        }
    )
    return {"type": "Card", "children": children}


def register() -> None:
    sections.register_core("dataChart", build_chart, cache_tables=cache_tables)
    sections.register_core("dataTable", build_table, cache_tables=cache_tables)
    sections.register_core("dataCard", build_card, cache_tables=cache_tables)
    sections.register_core("actionCard", build_action)
