"""Compile a Source Bridge session's confirmed lineage into live dashboard
widgets — one widget per parsed report visual (chart/table/card), positioned
to mirror the original report's own layout, not one static Card per mapped
table in a generic auto-arranged grid.

Superseded design (see ADR history / this module's own prior versions):
1. every confirmed field used to become a titled table preview — a bounded
   query run ONCE at ingest time, baked into a frozen ``kind:
   "staticSnapshot"`` widget tree, showing every column of the mapped table
   (audit columns and internal FK ids included) because table-level mapping
   only resolves *which table*, never *which columns a visual actually
   displayed*. That widget never re-queried, never reflected the report's
   actual chart type or position, and never used the confirmed
   DAX-measure/column-binding SQL this session already produces.
2. charts only, dropping every table/card visual entirely — a real ingested
   session had 12+ widgets (pivot tables, KPI cards, page-title notes)
   around the one or two charts anyone actually wanted, most showing
   partial/no data, which briefly motivated cutting table/card visuals out
   altogether. That went too far: a real report's own detail/record table
   (its main per-batch grid, not just a summary pivot) then never showed up
   at all — its own real complaint. Reverted; the actual fix for the
   original clutter complaint is (3) below, and applies regardless of
   category.
3. dropping a visual ENTIRELY (no divider, no note) the moment nothing on
   it is confirmed — meant to stop "still waiting on a mapping" placeholder
   clutter, but a whole report PAGE whose one chart's measure never
   auto-confirmed then vanished with no divider and no widgets at all,
   reading as "this page's data is gone" rather than "nothing on it is
   confirmed yet". A per-visual placeholder is still dropped (that clutter
   was real), but a page-title divider always shows for a multi-page report,
   with one explicit status note when the whole page has nothing live.

This version reads ``session["state"]["layout"]`` (parsed ``Report/Layout``
wireframe — see ``pbix/layout_parser.py``) and, for each ``ParsedVisual``,
resolves every one of its bindings against ``mappings.list_mappings()``
(table-level) and ``mappings.list_measure_mappings()`` (column/measure-level,
populated by ``propose_measure_sql``/``confirm_column_binding`` — see
``orchestrator._column_binding_prompt_section``). The result is a live
``bridgeTable``/``bridgeChart``/``bridgeCard`` widget per visual, each
storing only a small binding (``schema``, ``table``, columns/expression) —
re-queried live on every dashboard render via
``POST /api/bridge/dashboards/fetch``, the same "client self-fetches its own
binding" pattern the Sandbox dashboard's ``dbxChart``/``dbxTable`` widgets
already use. No SQL runs and no data is baked in at ingest time.

Every widget's grid position/size is derived from that same visual's real
``x``/``y``/``width``/``height`` (PowerBI pixel space, relative to its page's
own canvas size) — the ingested dashboard mirrors the original report's
layout, not a generic left-to-right auto-arrange. Multiple report pages
stack vertically in the one dashboard, each preceded by a page-title divider
(kept even though it's a "note" widget — a real section header, not a
placeholder — and shown even when that page ends up with no live widgets).

A visual whose bindings aren't all confirmed yet, or whose chart type/table
span isn't supported, is dropped entirely rather than shown as a
placeholder — real and useful mid-trace, but pure clutter on an
already-ingested dashboard.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from central_reporting_core.db import quote_ident

from central_reporting_agent.bridge.pbix.layout_parser import CATEGORY_ROLES, SERIES_ROLES, VALUE_ROLES

# PowerBI (and Highcharts) treat "bar" (horizontal bars) and "column"
# (vertical bars) as genuinely different chart types, not two names for the
# same shape — conflating them into one internal "bar" value (this module's
# earlier version) meant a real report's clusteredColumnChart (vertical, the
# overwhelmingly common PowerBI default) rendered sideways: Highcharts'
# `series.type: "bar"` always plots horizontally regardless of which axis
# the caller put the categories on. Kept as two separate sets/internal
# values so the vertical/horizontal distinction survives end-to-end.
_COLUMN_VISUAL_TYPES = frozenset(
    {
        "columnChart",
        "clusteredColumnChart",
        "stackedColumnChart",
        "hundredPercentStackedColumnChart",
    }
)
_BAR_VISUAL_TYPES = frozenset(
    {
        "barChart",
        "clusteredBarChart",
        "stackedBarChart",
        "hundredPercentStackedBarChart",
    }
)
_LINE_VISUAL_TYPES = frozenset({"lineChart"})
_AREA_VISUAL_TYPES = frozenset({"areaChart", "stackedAreaChart"})
_PIE_VISUAL_TYPES = frozenset({"pieChart", "donutChart"})
_WATERFALL_VISUAL_TYPES = frozenset({"waterfallChart"})
_FUNNEL_VISUAL_TYPES = frozenset({"funnel"})
_TREEMAP_VISUAL_TYPES = frozenset({"treemap"})
_GAUGE_VISUAL_TYPES = frozenset({"gauge"})

# Every entry here has a Highcharts series type and fits this module's
# category+value(+series) binding model. Genuinely NOT supported yet — falls
# back to a live table of the same confirmed columns rather than blocking:
# scatter/bubble (needs two independent value axes, not category+value — a
# different widget shape this module doesn't model), map/filledMap/
# shapeMap/azureMap (geo, needs shape files), decompositionTreeVisual/
# keyDriversVisual (AI-authoring visuals with no chart-data equivalent),
# ribbonChart (ranking-over-time, needs per-period rank computation),
# histogram (PowerBI computes its own bin edges; no raw equivalent),
# combo charts (two chart types + two value axes in one visual).
_CHART_TYPE_BY_VISUAL_TYPE: dict[str, str] = {
    **dict.fromkeys(_COLUMN_VISUAL_TYPES, "column"),
    **dict.fromkeys(_BAR_VISUAL_TYPES, "bar"),
    **dict.fromkeys(_LINE_VISUAL_TYPES, "line"),
    **dict.fromkeys(_AREA_VISUAL_TYPES, "area"),
    **dict.fromkeys(_PIE_VISUAL_TYPES, "pie"),
    **dict.fromkeys(_WATERFALL_VISUAL_TYPES, "waterfall"),
    **dict.fromkeys(_FUNNEL_VISUAL_TYPES, "funnel"),
    **dict.fromkeys(_TREEMAP_VISUAL_TYPES, "treemap"),
    **dict.fromkeys(_GAUGE_VISUAL_TYPES, "gauge"),
}

# A gauge plots one aggregated value with no category/group-by axis at all —
# structurally a card, just rendered as a dial. Every other chart type here
# needs a plain-column category binding to group by.
_SINGLE_VALUE_CHART_TYPES = frozenset({"gauge"})

# Dashboard grid constants — mirrors apps/frontend/lib/sandbox-store.ts's
# COLS/ROW_PX exactly, so a widget's on-screen proportions here match what
# the frontend grid actually renders.
_GRID_COLUMNS = 12
_GRID_ROW_PX = 80.0
_MIN_GRID_W = 2
_MIN_GRID_H = 1
_DEFAULT_PAGE_WIDTH = 1280.0
_DEFAULT_PAGE_HEIGHT = 720.0
_FALLBACK_SIZE = {"w": 8, "h": 4}
_PLACEHOLDER_FALLBACK_SIZE = {"w": 6, "h": 2}

# A bridgeTable's real row count is unknowable at ingest time (fetched live,
# client-side, per render) — mirroring the ORIGINAL PowerBI visual's real
# pixel height regardless produced a genuinely reported bug: a rich
# multi-column PowerBI pivotTable whose numeric measure columns never got
# confirmed shrank down to 1-2 plain columns and a couple of rows, but kept
# the tall box sized for the full original visual — a huge empty white
# gap under a nearly-empty table. A table scrolls its own body for
# overflow either way, so a smaller cap never hides real data; it only
# stops guessing a height for content this module can't see yet.
_MAX_TABLE_GRID_H = 6

# An ungrouped all-aggregate table returns EXACTLY ONE row by construction
# (no GROUP BY — every value expression collapses the whole table) — a real
# ingested dashboard rendered several of these one-row tables in 10x3 boxes
# ("Total Batches" showing a single plant/brand lookup row inside a mostly
# blank card, the user's own "doesn't look good" complaint). Size and width
# are capped to the content instead: header + one row needs 2 grid rows, and
# roughly 3 columns of width per displayed column.
_SINGLE_ROW_TABLE_GRID_H = 2
_SINGLE_ROW_TABLE_MIN_W = 4
_SINGLE_ROW_TABLE_W_PER_COLUMN = 3


def _widget_id() -> str:
    return "w_" + uuid.uuid4().hex[:16]


def _report_grid_pos(
    *, x: float, y: float, width: float, height: float, page_width: float, page_height: float, y_offset_rows: float
) -> dict[str, int]:
    """Map one visual's real PowerBI pixel position/size onto the
    dashboard's 12-column grid, preserving its relative position and
    proportions from the original report page — never a generic
    auto-arranged fallback layout when the source position is known."""
    page_width = page_width or _DEFAULT_PAGE_WIDTH
    page_height = page_height or _DEFAULT_PAGE_HEIGHT
    total_rows = max(1.0, page_height / _GRID_ROW_PX)
    grid_x = max(0, min(_GRID_COLUMNS - _MIN_GRID_W, round(x / page_width * _GRID_COLUMNS)))
    grid_w = max(_MIN_GRID_W, min(_GRID_COLUMNS - grid_x, round(width / page_width * _GRID_COLUMNS)))
    grid_y = max(0, round(y / page_height * total_rows) + y_offset_rows)
    grid_h = max(_MIN_GRID_H, round(height / page_height * total_rows))
    return {"x": int(grid_x), "y": int(grid_y), "w": int(grid_w), "h": int(grid_h)}


def _page_row_span(page: dict[str, Any]) -> float:
    return max(1.0, (page.get("height") or _DEFAULT_PAGE_HEIGHT) / _GRID_ROW_PX)


def _is_plain_column_expression(sql_expression: str | None, resolved_column: str | None) -> bool:
    """True when a confirmed binding's ``sql_expression`` is exactly a bare
    quoted reference to its own ``resolved_column`` — i.e. it went through
    ``confirm_column_binding``'s auto-confirm path, not
    ``propose_measure_sql``'s aggregate path. Only this shape is safe to
    select at row level in a table widget or use as a chart's group-by key:
    an aggregate expression (``MAX(...)``, ``SUM(...)``, ...) cannot be
    mixed with plain per-row columns in the same non-grouped ``SELECT``, and
    grouping by an aggregate makes no sense either."""
    if not sql_expression or not resolved_column:
        return False
    return sql_expression == quote_ident(resolved_column)


def _placeholder_widget(*, title: str, message: str, pos: dict[str, int]) -> dict[str, Any]:
    return {"id": _widget_id(), "kind": "note", "pos": pos, "title": title, "markdown": message}


def _safe_alias(name: str, *, used: set[str]) -> str:
    """A stable, unique, SQL-identifier-safe alias derived from a binding's
    report-side name (e.g. ``"Total Batches"`` -> ``"total_batches"``) — used
    only as the wire-format key for a grouped table's aggregate columns;
    ``quote_ident`` at fetch time still protects it from injection
    regardless of how it was derived."""
    base = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_").lower() or "value"
    if base[0].isdigit():
        base = f"v_{base}"
    alias = base
    n = 2
    while alias in used:
        alias = f"{base}_{n}"
        n += 1
    used.add(alias)
    return alias


def _table_widget(
    *,
    title: str,
    schema_name: str,
    table_name: str,
    plain_bindings: list[tuple[dict[str, Any], dict[str, Any]]],
    pos: dict[str, int],
) -> dict[str, Any] | None:
    """A live ``bridgeTable`` from whichever confirmed bindings this visual
    has — used both for a visual's own ``category == "table"`` case and as
    the fallback for an unsupported chart type.

    A PowerBI pivotTable/matrix visual (and even a plain tableEx) routinely
    mixes plain row-level columns with genuinely AGGREGATED measure columns
    in the same table (verified against a real uploaded report: 5 of 6 real
    table visuals had at least one aggregate/measure column — one pivotTable
    had 4 of its 8 columns be aggregates). Silently keeping only the plain
    columns (this function's earlier version) would gut a real pivot table
    down to just its grouping dimensions, dropping every number it actually
    exists to show. When any aggregate binding is present, this builds the
    GROUP BY shape instead (plain bindings become group-by columns,
    aggregate bindings become named value expressions); with none, it stays
    the simple flat column list — unchanged for the common all-plain case
    (e.g. a tableEx with no measure columns at all)."""
    pos = {**pos, "h": min(pos["h"], _MAX_TABLE_GRID_H)}
    plain = [
        (binding, confirmed)
        for binding, confirmed in plain_bindings
        if _is_plain_column_expression(confirmed.get("sql_expression"), confirmed.get("resolved_column"))
    ]
    aggregate = [
        (binding, confirmed)
        for binding, confirmed in plain_bindings
        if confirmed.get("sql_expression")
        and not _is_plain_column_expression(confirmed.get("sql_expression"), confirmed.get("resolved_column"))
    ]
    if not plain and not aggregate:
        return None

    if not aggregate:
        columns = [confirmed["resolved_column"] for _binding, confirmed in plain]
        labels = {confirmed["resolved_column"]: binding["display_name"] for binding, confirmed in plain}
        return {
            "id": _widget_id(),
            "kind": "bridgeTable",
            "pos": pos,
            "title": title,
            "schema_name": schema_name,
            "table": table_name,
            "columns": columns,
            "columnLabels": labels,
        }

    used_aliases: set[str] = set()
    group_by_columns = [confirmed["resolved_column"] for _binding, confirmed in plain]
    labels = {confirmed["resolved_column"]: binding["display_name"] for binding, confirmed in plain}
    value_exprs: list[dict[str, str]] = []
    for binding, confirmed in aggregate:
        alias = _safe_alias(binding["column"], used=used_aliases)
        value_exprs.append({"alias": alias, "expr": confirmed["sql_expression"]})
        labels[alias] = binding["display_name"]
    all_columns = [*group_by_columns, *(v["alias"] for v in value_exprs)]
    if not group_by_columns:
        # One-row-by-construction — see _SINGLE_ROW_TABLE_GRID_H.
        pos = {
            **pos,
            "h": _SINGLE_ROW_TABLE_GRID_H,
            "w": min(pos["w"], max(_SINGLE_ROW_TABLE_MIN_W, _SINGLE_ROW_TABLE_W_PER_COLUMN * len(all_columns))),
        }
    return {
        "id": _widget_id(),
        "kind": "bridgeTable",
        "pos": pos,
        "title": title,
        "schema_name": schema_name,
        "table": table_name,
        "columns": all_columns,
        "columnLabels": labels,
        "groupByColumns": group_by_columns,
        "valueExprs": value_exprs,
    }


def _chart_or_table_widget(
    *,
    title: str,
    visual_type: str | None,
    schema_name: str,
    table_name: str,
    resolved: list[tuple[dict[str, Any], dict[str, Any]]],
    pos: dict[str, int],
) -> dict[str, Any] | None:
    chart_type = _CHART_TYPE_BY_VISUAL_TYPE.get(visual_type or "")
    value_binding = next((r for r in resolved if r[0]["role"] in VALUE_ROLES), None)

    if chart_type in _SINGLE_VALUE_CHART_TYPES:
        if value_binding is None:
            return _table_widget(
                title=title, schema_name=schema_name, table_name=table_name, plain_bindings=resolved, pos=pos
            )
        value_bind, value_confirmed = value_binding
        return {
            "id": _widget_id(),
            "kind": "bridgeChart",
            "pos": pos,
            "title": title,
            "schema_name": schema_name,
            "table": table_name,
            "chartType": chart_type,
            "valueExpr": value_confirmed["sql_expression"],
            "valueLabel": value_bind["display_name"],
        }

    category_binding = next((r for r in resolved if r[0]["role"] in CATEGORY_ROLES), None)
    category_is_plain = category_binding is not None and _is_plain_column_expression(
        category_binding[1].get("sql_expression"), category_binding[1].get("resolved_column")
    )
    if chart_type is None or category_binding is None or value_binding is None or not category_is_plain:
        # Unsupported chart type, or missing/non-plain axes this chart type
        # needs — fall back to a live table of the same confirmed columns
        # rather than blocking this visual entirely.
        return _table_widget(
            title=title, schema_name=schema_name, table_name=table_name, plain_bindings=resolved, pos=pos
        )

    cat_binding, cat_confirmed = category_binding
    value_bind, value_confirmed = value_binding
    widget: dict[str, Any] = {
        "id": _widget_id(),
        "kind": "bridgeChart",
        "pos": pos,
        "title": title,
        "schema_name": schema_name,
        "table": table_name,
        "chartType": chart_type,
        "groupBy": cat_confirmed["resolved_column"],
        "groupByLabel": cat_binding["display_name"],
        "valueExpr": value_confirmed["sql_expression"],
        "valueLabel": value_bind["display_name"],
    }
    if chart_type not in {"line", "area"}:
        # A ranking-shaped chart (column/bar/pie/...) over a high-cardinality
        # category MUST order by the aggregated value: the fetch defaults to
        # ORDER BY category, so a per-batch chart LIMIT-200s the first 200
        # batch numbers alphabetically — an arbitrary slice — instead of the
        # top offenders the original report showed. Line/area keep the
        # category-order default (their x axis is a sequence, usually time).
        widget["order"] = "value desc"
    series_binding = next((r for r in resolved if r[0]["role"] in SERIES_ROLES), None)
    if series_binding is not None:
        series_bind, series_confirmed = series_binding
        if _is_plain_column_expression(series_confirmed.get("sql_expression"), series_confirmed.get("resolved_column")):
            widget["seriesColumn"] = series_confirmed["resolved_column"]
            widget["seriesLabel"] = series_bind["display_name"]
    return widget


def _card_widget(
    *,
    title: str,
    schema_name: str,
    table_name: str,
    resolved: list[tuple[dict[str, Any], dict[str, Any]]],
    pos: dict[str, int],
) -> dict[str, Any]:
    value_binding = next((r for r in resolved if r[0]["role"] in VALUE_ROLES), resolved[0])
    binding, confirmed = value_binding
    return {
        "id": _widget_id(),
        "kind": "bridgeCard",
        "pos": pos,
        "title": title,
        "schema_name": schema_name,
        "table": table_name,
        "valueExpr": confirmed["sql_expression"],
        "valueLabel": binding["display_name"],
    }


def _build_one_widget(
    visual: dict[str, Any],
    page: dict[str, Any],
    y_offset_rows: float,
    tables_by_field: dict[str, dict[str, Any]],
    bindings_by_key: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any] | None:
    category = visual.get("category")
    bindings: list[dict[str, Any]] = visual.get("bindings") or []
    title = visual.get("title") or f"Untitled {category or 'visual'}"

    pos = _report_grid_pos(
        x=visual.get("x") or 0,
        y=visual.get("y") or 0,
        width=visual.get("width") or (page.get("width") or _DEFAULT_PAGE_WIDTH) / 3,
        height=visual.get("height") or (page.get("height") or _DEFAULT_PAGE_HEIGHT) / 4,
        page_width=page.get("width") or _DEFAULT_PAGE_WIDTH,
        page_height=page.get("height") or _DEFAULT_PAGE_HEIGHT,
        y_offset_rows=y_offset_rows,
    )

    # Reverted a prior "charts only" restriction here: an ingested dashboard
    # briefly only ever built chart visuals, dropping every table/card —
    # meant to fix a real complaint about 12+ mostly-broken widgets, but the
    # actual fix for that (dropping pure placeholders entirely — see below —
    # and no longer attaching the noisy "N columns not yet mapped" note) was
    # made separately and applies regardless of category. Charts-only then
    # went too far the other way: a real report's own detail/record table
    # (e.g. its main per-batch grid, not just a summary pivot) never showed
    # up at all, which is its own real complaint. Table/card visuals are
    # back; the placeholder/partial-note fixes are what actually keeps this
    # honest instead of cluttered.
    if category not in {"table", "chart", "card"} or not bindings:
        return None

    field_ids = {b["table"] for b in bindings}
    if len(field_ids) != 1:
        return _placeholder_widget(
            title=title,
            message="This visual spans more than one report table — not yet supported for a live widget.",
            pos=pos,
        )
    field_id = next(iter(field_ids))

    table_mapping = tables_by_field.get(field_id)
    if table_mapping is None:
        return _placeholder_widget(
            title=title, message=f"{field_id!r} hasn't been mapped to a source table yet.", pos=pos
        )

    resolved: list[tuple[dict[str, Any], dict[str, Any]]] = []
    unresolved_labels: list[str] = []
    for binding in bindings:
        confirmed = bindings_by_key.get((field_id, binding["column"]))
        if confirmed is None:
            unresolved_labels.append(binding["display_name"])
        else:
            resolved.append((binding, confirmed))

    # Only a hard placeholder when NOTHING on this visual is usable —
    # not when merely SOME columns are still unconfirmed/declined. A
    # visual whose other bindings genuinely resolve (verified against a
    # real ingested session: a "Plant Name"/"Plant ID" pair confirmed on a
    # table with several other still-pending or intentionally-declined
    # measures) must still render those columns live; discarding the whole
    # visual because of the columns that AREN'T ready threw away data the
    # human already went to the trouble of confirming.
    if not resolved:
        return _placeholder_widget(
            title=title, message=f"Still waiting on a confirmed mapping for: {', '.join(unresolved_labels)}.", pos=pos
        )

    schema_name = table_mapping["resolved_schema"]
    table_name = table_mapping["resolved_table"]

    if category == "table":
        widget = _table_widget(
            title=title, schema_name=schema_name, table_name=table_name, plain_bindings=resolved, pos=pos
        )
        if widget is None:
            return _placeholder_widget(
                title=title, message="No plain columns are confirmed for this table yet.", pos=pos
            )
        return widget

    if category == "card":
        return _card_widget(title=title, schema_name=schema_name, table_name=table_name, resolved=resolved, pos=pos)

    # category == "chart"
    widget = _chart_or_table_widget(
        title=title,
        visual_type=visual.get("visual_type"),
        schema_name=schema_name,
        table_name=table_name,
        resolved=resolved,
        pos=pos,
    )
    if widget is None:
        return _placeholder_widget(title=title, message="No plain columns are confirmed for this visual yet.", pos=pos)
    return widget


def _fallback_table_widgets(
    tables_by_field: dict[str, dict[str, Any]], measure_mappings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Used when no layout was parsed for this report (or it produced no
    usable visuals) — one live table per confirmed table-level mapping,
    showing whichever columns were confirmed (never every column), grouped
    exactly like ``_table_widget`` when any of them are aggregates rather
    than dropping them, auto-arranged left-to-right since there's no
    original position to mirror."""
    confirmed_by_field: dict[str, list[dict[str, Any]]] = {}
    for m in measure_mappings:
        if m["measure_name"] and m.get("sql_expression"):
            confirmed_by_field.setdefault(m["field_id"], []).append(m)

    widgets: list[dict[str, Any]] = []
    for field_id, table_mapping in tables_by_field.items():
        confirmed_cols = confirmed_by_field.get(field_id, [])
        if not confirmed_cols:
            widgets.append(
                _placeholder_widget(
                    title=field_id,
                    message=(
                        f"Mapped to {table_mapping['resolved_schema']}.{table_mapping['resolved_table']}, "
                        "but no columns are confirmed yet — no live widget to show."
                    ),
                    pos={"x": 0, "y": 0, **_PLACEHOLDER_FALLBACK_SIZE},
                )
            )
            continue

        plain = [
            c for c in confirmed_cols if _is_plain_column_expression(c.get("sql_expression"), c.get("resolved_column"))
        ]
        aggregate = [c for c in confirmed_cols if c not in plain]
        widget: dict[str, Any] = {
            "id": _widget_id(),
            "pos": {"x": 0, "y": 0, **_FALLBACK_SIZE},
            "title": field_id,
            "schema_name": table_mapping["resolved_schema"],
            "table": table_mapping["resolved_table"],
        }
        if not aggregate:
            widget["kind"] = "bridgeTable"
            widget["columns"] = [c["resolved_column"] for c in plain]
            widget["columnLabels"] = {c["resolved_column"]: c["measure_name"] for c in plain}
        else:
            used_aliases: set[str] = set()
            group_by_columns = [c["resolved_column"] for c in plain]
            labels = {c["resolved_column"]: c["measure_name"] for c in plain}
            value_exprs: list[dict[str, str]] = []
            for c in aggregate:
                alias = _safe_alias(c["measure_name"], used=used_aliases)
                value_exprs.append({"alias": alias, "expr": c["sql_expression"]})
                labels[alias] = c["measure_name"]
            all_columns = [*group_by_columns, *(v["alias"] for v in value_exprs)]
            if not group_by_columns:
                # One-row-by-construction — see _SINGLE_ROW_TABLE_GRID_H.
                widget["pos"] = {
                    **widget["pos"],
                    "h": _SINGLE_ROW_TABLE_GRID_H,
                    "w": min(
                        widget["pos"]["w"],
                        max(_SINGLE_ROW_TABLE_MIN_W, _SINGLE_ROW_TABLE_W_PER_COLUMN * len(all_columns)),
                    ),
                }
            widget["kind"] = "bridgeTable"
            widget["columns"] = all_columns
            widget["columnLabels"] = labels
            widget["groupByColumns"] = group_by_columns
            widget["valueExprs"] = value_exprs
        widgets.append(widget)
    return _auto_layout(widgets)


def build_visual_widgets(
    *,
    layout_state: dict[str, Any] | None,
    table_mappings: list[dict[str, Any]],
    measure_mappings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One live widget per parsed report visual, positioned to mirror the
    original report's own layout — never a raw table dump, never a generic
    auto-arranged grid when the real position is known.

    ``table_mappings``/``measure_mappings`` are ``mappings.list_mappings()``/
    ``mappings.list_measure_mappings()``'s own return shapes, passed straight
    through from ``orchestrator.ingest_session``."""
    tables_by_field = {m["field_id"]: m for m in table_mappings}
    bindings_by_key = {(m["field_id"], m["measure_name"]): m for m in measure_mappings if m["measure_name"]}

    pages = (layout_state or {}).get("pages") or []
    if not pages:
        return _fallback_table_widgets(tables_by_field, measure_mappings)

    widgets: list[dict[str, Any]] = []
    # True the moment ANY visual reaches _build_one_widget and comes back
    # non-None — a placeholder counts, since a placeholder means the layout
    # DID have a real table/chart/card visual, just not (yet) a usable one.
    # Only when this stays False (every visual was a filter/slicer, or
    # every page's visuals list was empty) does "the layout produced no
    # widgets" mean "there was nothing to build from" — the case the
    # no-layout fallback below exists for. Without this distinction, a
    # layout whose visuals are real but all still-unmapped (so every one
    # gets dropped as a placeholder, per the filter below) would look
    # identical to "no layout at all" and incorrectly resurrect those same
    # dropped placeholders through the unrelated one-row-per-table fallback.
    any_visual_attempted = False
    y_offset = 0.0
    multi_page = len(pages) > 1
    for page in pages:
        # `page` lets the dashboard's page selector group these without having
        # to re-derive the grouping from the divider note below.
        page_name = page.get("display_name") or "Page"
        page_widgets: list[dict[str, Any]] = []
        for visual in page.get("visuals", []) or []:
            widget = _build_one_widget(visual, page, y_offset, tables_by_field, bindings_by_key)
            if widget is not None:
                any_visual_attempted = True
                # A visual with nothing usable yet becomes a "still waiting
                # on a mapping" placeholder — real for a human tracing the
                # session live, but pure clutter on an already-ingested
                # dashboard: most report pages have several visuals nothing
                # was ever confirmed for, and a dashboard full of
                # "waiting on..." notes reads as broken rather than as a
                # smaller, honest set of real widgets. Every
                # `_placeholder_widget(...)` call in `_build_one_widget`
                # returns `kind: "note"` — the only "note" widgets this
                # function ever produces besides the page-title divider
                # below — so this drops exactly the placeholders.
                if widget.get("kind") != "note":
                    page_widgets.append({**widget, "page": page_name})
        # The divider always shows for a multi-page report, even when this
        # page ends up with zero real widgets — a real session had a whole
        # report page (its own chart included) silently vanish with no
        # divider and no widgets at all, reading as "this page's data is
        # gone" rather than "nothing on it is confirmed yet". Showing the
        # divider plus one explicit status line costs one extra row and
        # tells the truth; disappearing entirely does not.
        if multi_page:
            widgets.append(
                {
                    "id": _widget_id(),
                    "kind": "note",
                    "pos": {"x": 0, "y": int(y_offset), "w": _GRID_COLUMNS, "h": 1},
                    "title": page_name,
                    "page": page_name,
                    # Explicit "report page" framing, not just the bare
                    # name — a page named e.g. "Back ups" read as some
                    # unexplained system artifact without it, when it's
                    # really just the original PBIX report's own page name.
                    "markdown": f"Report page: **{page_name}**",
                }
            )
            y_offset += 1
        if page_widgets:
            widgets.extend(page_widgets)
        elif multi_page:
            widgets.append(
                {
                    "id": _widget_id(),
                    "kind": "note",
                    "pos": {"x": 0, "y": int(y_offset), "w": _GRID_COLUMNS, "h": 1},
                    "title": "Nothing live yet",
                    "page": page_name,
                    "markdown": "Nothing on this page has a confirmed mapping yet — re-run tracing or confirm its columns/measures to populate it.",
                }
            )
            y_offset += 1
        y_offset += _page_row_span(page)

    if any_visual_attempted:
        return _compact_vertical_gaps(widgets)
    return _compact_vertical_gaps(widgets) or _fallback_table_widgets(tables_by_field, measure_mappings)


def _compact_vertical_gaps(widgets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove grid rows no widget occupies. Position-mirroring reserves every
    page's full row span and keeps each surviving widget at its original
    offset — but most report pages lose visuals at ingest (slicers, dropped
    placeholders for still-unconfirmed pivots/cards), and each one leaves its
    rows behind as dead whitespace (a real ingested dashboard had a 7-row
    blank band above one page's sole surviving table). Deleting only
    fully-empty rows preserves relative order, side-by-side rows, and every
    widget's height — a widget's own span never contains an empty row, so
    spans stay contiguous and no overlap can be introduced."""
    occupied: set[int] = set()
    for w in widgets:
        occupied.update(range(w["pos"]["y"], w["pos"]["y"] + w["pos"]["h"]))
    new_row = {row: i for i, row in enumerate(sorted(occupied))}
    return [{**w, "pos": {**w["pos"], "y": new_row[w["pos"]["y"]]}} for w in widgets]


def _auto_layout(widgets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Simple left-to-right, wrap-at-12-columns grid placement — used only
    when there's no real report position to mirror (the no-layout fallback
    path)."""
    x = 0
    y = 0
    row_height = 0
    laid_out: list[dict[str, Any]] = []
    for widget in widgets:
        w = widget["pos"]["w"]
        h = widget["pos"]["h"]
        if x + w > _GRID_COLUMNS and x > 0:
            x = 0
            y += row_height
            row_height = 0
        laid_out.append({**widget, "pos": {**widget["pos"], "x": x, "y": y}})
        x += w
        row_height = max(row_height, h)
    return laid_out


def build_dashboard_payload(
    *,
    report_title: str,
    widgets: list[dict[str, Any]],
    custom_filters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The ``dashboard`` object shape expected by ``POST /api/dashboards`` —
    see ``central_reporting_agent.saved_dashboards._clean_dashboard`` for the
    receiving side's contract (widgets: list, mode/filters/watch defaulted
    there if omitted). Widgets already carry their final ``pos`` (mirroring
    the report layout, or auto-arranged in the no-layout fallback case) —
    nothing further to lay out here. ``custom_filters`` are the dashboard's
    dynamic filter chips (see the frontend's DashboardCustomFilter), seeded
    at ingest from the domain's live entity vocabulary."""
    payload: dict[str, Any] = {"widgets": widgets}
    if custom_filters:
        payload["customFilters"] = custom_filters
    return payload
