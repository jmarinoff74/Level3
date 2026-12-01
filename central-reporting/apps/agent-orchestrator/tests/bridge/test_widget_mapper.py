"""Tests for the pure, DB-free widget-building parts of canvas.widget_mapper —
one live widget per parsed report visual, never a static full-table dump.

The live re-fetch itself (POST /api/bridge/dashboards/fetch) needs a real
governed Postgres connection and isn't exercised here — see
pg_bridge_connector's own tests for the connector, and test_main.py for the
route's governance behavior.
"""

from __future__ import annotations

from central_reporting_agent.bridge.canvas.widget_mapper import build_dashboard_payload, build_visual_widgets


def _table_mapping(field_id: str, *, schema: str = "po_adh", table: str = "txn_po_dtl") -> dict:
    return {"field_id": field_id, "resolved_schema": schema, "resolved_table": table, "resolved_column": None}


def _plain_binding(field_id: str, column: str, *, display_name: str | None = None) -> dict:
    """A confirmed measure_mappings row for a plain 1:1 column — the shape
    produced by the confirm_column_binding tool (sql_expression is exactly
    quote_ident(resolved_column))."""
    return {
        "field_id": field_id,
        "measure_name": column,
        "resolved_column": column,
        "sql_expression": f'"{column}"',
    }


def _aggregate_binding(field_id: str, measure_name: str, *, resolved_column: str, sql_expression: str) -> dict:
    """A confirmed measure_mappings row for a derived/aggregate value — the
    shape produced by propose_measure_sql + human approval."""
    return {
        "field_id": field_id,
        "measure_name": measure_name,
        "resolved_column": resolved_column,
        "sql_expression": sql_expression,
    }


def _binding(role: str, table: str, column: str, *, display_name: str | None = None, is_measure: bool = False) -> dict:
    return {
        "role": role,
        "table": table,
        "column": column,
        "display_name": display_name or column,
        "is_measure": is_measure,
    }


def _visual(
    *,
    category: str,
    bindings: list[dict],
    visual_type: str | None = None,
    title: str = "A Visual",
    x: float = 0,
    y: float = 0,
    width: float = 320,
    height: float = 240,
) -> dict:
    return {
        "id": "v1",
        "visual_type": visual_type,
        "category": category,
        "title": title,
        "field_ids": list({b["table"] for b in bindings}),
        "bindings": bindings,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
    }


def _layout(*visuals: dict, page_width: float = 1280, page_height: float = 720) -> dict:
    return {"pages": [{"display_name": "Page 1", "width": page_width, "height": page_height, "visuals": list(visuals)}]}


def test_table_visual_becomes_a_live_bridge_table_with_only_confirmed_columns() -> None:
    """Table/card visuals are real widgets again (a "charts only" restriction
    was tried and reverted — a real report's own detail/record table never
    showing up at all was its own complaint) — see this module's docstring."""
    visual = _visual(
        category="table",
        bindings=[
            _binding("Values", "On Time", "brand_nm", display_name="Brand"),
            _binding("Values", "On Time", "batch_num", display_name="Batch"),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _plain_binding("On Time", "brand_nm"),
            _plain_binding("On Time", "batch_num"),
        ],
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeTable"
    assert widget["schema_name"] == "po_adh"
    assert widget["table"] == "txn_po_dtl"
    assert set(widget["columns"]) == {"brand_nm", "batch_num"}
    assert widget["columnLabels"]["brand_nm"] == "Brand"
    # never a raw SELECT * dump — no audit/internal columns anyone didn't bind
    assert "aud_load_user_id" not in widget["columns"]


def test_pivot_table_visual_keeps_its_aggregate_columns_grouped_by_its_plain_columns() -> None:
    """Regression guard: a real uploaded report's pivotTable ("Total
    Batches") had 4 plain Rows/Columns bindings and 4 aggregate Values
    bindings — the aggregate ones (the actual numbers the table exists to
    show) were being silently dropped entirely, leaving only the grouping
    dimensions. This is the same shape: mixed plain + aggregate bindings in
    one table-category visual."""
    visual = _visual(
        category="table",
        visual_type="pivotTable",
        bindings=[
            _binding("Rows", "On Time", "plant_id", display_name="Plant ID"),
            _binding("Rows", "On Time", "plant_nm", display_name="Plant Name"),
            _binding("Values", "On Time", "Total Batches", display_name="Total Batches", is_measure=True),
            _binding("Values", "On Time", "Late Batches", display_name="Late Batches", is_measure=True),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _plain_binding("On Time", "plant_id"),
            _plain_binding("On Time", "plant_nm"),
            _aggregate_binding(
                "On Time", "Total Batches", resolved_column="batch_id", sql_expression="COUNT(batch_id)"
            ),
            _aggregate_binding(
                "On Time",
                "Late Batches",
                resolved_column="batch_id",
                sql_expression="COUNT(batch_id) FILTER (WHERE is_late)",
            ),
        ],
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeTable"
    assert widget["groupByColumns"] == ["plant_id", "plant_nm"]
    assert widget["valueExprs"] == [
        {"alias": "total_batches", "expr": "COUNT(batch_id)"},
        {"alias": "late_batches", "expr": "COUNT(batch_id) FILTER (WHERE is_late)"},
    ]
    assert widget["columns"] == ["plant_id", "plant_nm", "total_batches", "late_batches"]
    assert widget["columnLabels"]["total_batches"] == "Total Batches"
    assert widget["columnLabels"]["plant_id"] == "Plant ID"
    # never a raw SELECT * dump — no audit/internal columns anyone didn't bind
    assert "aud_load_user_id" not in widget["columns"]


def test_table_visual_with_only_aggregate_columns_has_no_group_by() -> None:
    visual = _visual(
        category="table",
        bindings=[_binding("Values", "On Time", "Total Batches", display_name="Total Batches", is_measure=True)],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _aggregate_binding("On Time", "Total Batches", resolved_column="batch_id", sql_expression="COUNT(batch_id)")
        ],
    )

    widget = widgets[0]
    assert widget["groupByColumns"] == []
    assert widget["valueExprs"] == [{"alias": "total_batches", "expr": "COUNT(batch_id)"}]


def test_clustered_column_chart_visual_becomes_a_live_bridge_chart_with_vertical_bars() -> None:
    """clusteredColumnChart is PowerBI's vertical-bar chart — the overwhelmingly
    common default — and must map to Highcharts' "column" type, not "bar".
    Highcharts' "bar" series type always renders horizontally regardless of
    which axis carries the categories, so conflating the two (this module's
    earlier behavior) rendered every real column chart sideways."""
    visual = _visual(
        category="chart",
        visual_type="clusteredColumnChart",
        title="On Time by Brand",
        bindings=[
            _binding("Category", "On Time", "brand_nm", display_name="Brand"),
            _binding("Y", "On Time", "Days Late Measure", display_name="Days Late", is_measure=True),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _plain_binding("On Time", "brand_nm"),
            _aggregate_binding(
                "On Time",
                "Days Late Measure",
                resolved_column="days_late_power_bi",
                sql_expression="MAX(days_late_power_bi::numeric)",
            ),
        ],
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeChart"
    assert widget["chartType"] == "column"
    assert widget["groupBy"] == "brand_nm"
    assert widget["valueExpr"] == "MAX(days_late_power_bi::numeric)"
    assert widget["title"] == "On Time by Brand"


def test_clustered_bar_chart_visual_becomes_a_live_bridge_chart_with_horizontal_bars() -> None:
    """clusteredBarChart is PowerBI's actual horizontal-bar type — distinct
    from clusteredColumnChart, and must still map to "bar"."""
    visual = _visual(
        category="chart",
        visual_type="clusteredBarChart",
        title="On Time by Brand",
        bindings=[
            _binding("Category", "On Time", "brand_nm", display_name="Brand"),
            _binding("Y", "On Time", "Days Late Measure", display_name="Days Late", is_measure=True),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _plain_binding("On Time", "brand_nm"),
            _aggregate_binding(
                "On Time",
                "Days Late Measure",
                resolved_column="days_late_power_bi",
                sql_expression="MAX(days_late_power_bi::numeric)",
            ),
        ],
    )

    assert widgets[0]["chartType"] == "bar"


def test_chart_with_unsupported_visual_type_falls_back_to_a_live_table() -> None:
    """scatterChart needs two independent value axes (not category+value) —
    genuinely out of scope, unlike gauge/waterfall/funnel/treemap which this
    module does support (see _CHART_TYPE_BY_VISUAL_TYPE)."""
    visual = _visual(
        category="chart",
        visual_type="scatterChart",
        bindings=[
            _binding("Category", "On Time", "brand_nm", display_name="Brand"),
            _binding("Y", "On Time", "batch_num", display_name="Batch"),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm"), _plain_binding("On Time", "batch_num")],
    )

    assert len(widgets) == 1
    assert widgets[0]["kind"] == "bridgeTable"


def test_chart_with_non_plain_category_binding_falls_back_to_a_live_table() -> None:
    """A GROUP BY key must itself be a plain column — grouping by an
    aggregate expression makes no sense."""
    visual = _visual(
        category="chart",
        visual_type="barChart",
        bindings=[
            _binding("Category", "On Time", "Status Measure", display_name="Status", is_measure=True),
            _binding("Y", "On Time", "batch_num", display_name="Batch"),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _aggregate_binding(
                "On Time", "Status Measure", resolved_column="status_raw", sql_expression="MAX(status_raw)"
            ),
            _plain_binding("On Time", "batch_num"),
        ],
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeTable"
    # the aggregate binding still shows up — grouped by the plain column,
    # with the aggregate as a named value expression — never silently dropped
    assert widget["groupByColumns"] == ["batch_num"]
    assert widget["valueExprs"] == [{"alias": "status_measure", "expr": "MAX(status_raw)"}]
    assert widget["columns"] == ["batch_num", "status_measure"]


def test_card_visual_becomes_a_live_bridge_card() -> None:
    visual = _visual(
        category="card",
        bindings=[_binding("Values", "On Time", "Days Late Measure", display_name="Days Late", is_measure=True)],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _aggregate_binding(
                "On Time",
                "Days Late Measure",
                resolved_column="days_late_power_bi",
                sql_expression="AVG(days_late_power_bi::numeric)",
            )
        ],
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeCard"
    assert widget["valueExpr"] == "AVG(days_late_power_bi::numeric)"
    assert widget["valueLabel"] == "Days Late"


def test_series_role_adds_a_series_column_when_it_is_plain() -> None:
    visual = _visual(
        category="chart",
        visual_type="lineChart",
        bindings=[
            _binding("Category", "On Time", "period_dt", display_name="Period"),
            _binding("Y", "On Time", "batch_num", display_name="Batch"),
            _binding("Series", "On Time", "brand_nm", display_name="Brand"),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _plain_binding("On Time", "period_dt"),
            _plain_binding("On Time", "batch_num"),
            _plain_binding("On Time", "brand_nm"),
        ],
    )

    widget = widgets[0]
    assert widget["kind"] == "bridgeChart"
    assert widget["seriesColumn"] == "brand_nm"


def test_visual_with_an_unresolved_binding_is_dropped_not_shown_as_a_placeholder() -> None:
    """A visual with nothing usable yet is simply omitted from the ingested
    dashboard — a "still waiting on a confirmed mapping" note is real and
    useful mid-trace, but pure clutter once a session is ingested: a real
    report page routinely has several visuals nothing was ever confirmed
    for, and a dashboard full of "waiting on..." notes reads as broken
    rather than as a smaller, honest set of real widgets."""
    visual = _visual(
        category="table",
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[],  # nothing confirmed yet
    )

    assert widgets == []


def test_visual_with_some_columns_confirmed_and_some_not_still_renders_the_confirmed_ones() -> None:
    """A real ingested session confirmed 'Plant Name'/'Plant ID' on a table
    whose other columns (Total Batches, Late Batches, Month Year, ...) were
    still pending/declined — the whole visual rendered as a blank
    placeholder anyway, discarding the columns the human had already gone
    to the trouble of confirming. Only an ENTIRELY unconfirmed visual should
    ever fall back to a placeholder; a partially-confirmed one must render
    what it has, with a note about what's still missing."""
    visual = _visual(
        category="table",
        bindings=[
            _binding("Rows", "On Time", "plant_nm", display_name="Plant Name"),
            _binding("Values", "On Time", "total_batches", display_name="Total Batches"),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "plant_nm")],  # Total Batches still unconfirmed
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeTable"
    assert widget["columns"] == ["plant_nm"]
    assert "partialNote" not in widget


def test_visual_with_no_table_mapping_is_dropped() -> None:
    visual = _visual(
        category="table",
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    widgets = build_visual_widgets(layout_state=_layout(visual), table_mappings=[], measure_mappings=[])

    assert widgets == []


def test_visual_spanning_multiple_tables_is_dropped() -> None:
    visual = _visual(
        category="table",
        bindings=[
            _binding("Values", "On Time", "brand_nm", display_name="Brand"),
            _binding("Values", "Batch Detail", "batch_num", display_name="Batch"),
        ],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time"), _table_mapping("Batch Detail")],
        measure_mappings=[_plain_binding("On Time", "brand_nm"), _plain_binding("Batch Detail", "batch_num")],
    )

    assert widgets == []


def test_report_with_only_filter_visuals_falls_back_to_confirmed_table_mappings() -> None:
    """A filter/slicer visual never becomes its own widget, but a report
    whose layout has no chart/table/card visuals at all should still fall
    back to a live table per confirmed mapping — same as no layout at all —
    rather than leaving the dashboard empty."""
    visual = _visual(category="filter", bindings=[_binding("Values", "On Time", "brand_nm")])
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm")],
    )

    assert len(widgets) == 1
    assert widgets[0]["kind"] == "bridgeTable"
    assert widgets[0]["columns"] == ["brand_nm"]


def test_no_layout_falls_back_to_one_live_table_per_confirmed_table_mapping() -> None:
    widgets = build_visual_widgets(
        layout_state=None,
        table_mappings=[_table_mapping("On Time"), _table_mapping("Batch Detail", table="txn_batch_dtl")],
        measure_mappings=[
            _plain_binding("On Time", "brand_nm"),
            _plain_binding("On Time", "batch_num"),
        ],
    )

    assert len(widgets) == 2
    by_title = {w["title"]: w for w in widgets}
    assert by_title["On Time"]["kind"] == "bridgeTable"
    assert set(by_title["On Time"]["columns"]) == {"brand_nm", "batch_num"}
    # a mapped table with zero confirmed plain columns still gets *something*, never SELECT *
    assert by_title["Batch Detail"]["kind"] == "note"


def test_empty_layout_pages_also_triggers_the_fallback() -> None:
    widgets = build_visual_widgets(
        layout_state={"pages": []},
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm")],
    )

    assert len(widgets) == 1
    assert widgets[0]["kind"] == "bridgeTable"


def test_gauge_visual_becomes_a_single_value_bridge_chart() -> None:
    """A gauge has no category/group-by axis at all — one aggregated value,
    rendered as a dial rather than a plain number."""
    visual = _visual(
        category="chart",
        visual_type="gauge",
        bindings=[_binding("Values", "On Time", "Days Late Measure", display_name="Days Late", is_measure=True)],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _aggregate_binding(
                "On Time",
                "Days Late Measure",
                resolved_column="days_late_power_bi",
                sql_expression="AVG(days_late_power_bi::numeric)",
            )
        ],
    )

    assert len(widgets) == 1
    widget = widgets[0]
    assert widget["kind"] == "bridgeChart"
    assert widget["chartType"] == "gauge"
    assert widget["valueExpr"] == "AVG(days_late_power_bi::numeric)"
    assert "groupBy" not in widget


def test_widget_position_mirrors_the_original_report_visual() -> None:
    """The whole point of this pass: an ingested dashboard's layout should
    mirror the original PowerBI report's layout, not a generic auto-arrange —
    a visual positioned at the left half of a 1280x720 page should land on
    the left half of the 12-column grid, proportionally sized."""
    visual = _visual(
        category="chart",
        visual_type="pivotTable",
        x=0,
        y=0,
        width=640,
        height=360,
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual, page_width=1280, page_height=720),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm")],
    )

    pos = widgets[0]["pos"]
    assert pos["x"] == 0
    assert pos["w"] == 6  # half of 12 columns, matching half the page width
    assert pos["h"] == 4  # half of 720/80 = 9 rows, rounded


def test_table_widget_height_is_capped_regardless_of_the_original_visual_size() -> None:
    """Real reported bug: a rich PowerBI pivotTable whose numeric measure
    columns never got confirmed shrank down to a couple of plain columns and
    maybe one row, but still mirrored the ORIGINAL visual's tall real pixel
    height — a huge empty white gap under a nearly-empty table. A table's
    real row count is unknowable at ingest time and it scrolls its own body
    regardless, so height is capped rather than guessed."""
    visual = _visual(
        category="table",
        x=0,
        y=0,
        width=1280,
        height=2000,  # a tall real PowerBI pivotTable
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(visual, page_width=1280, page_height=2000),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm")],
    )

    assert widgets[0]["pos"]["h"] <= 6


def test_two_visuals_side_by_side_in_the_report_stay_side_by_side() -> None:
    left = _visual(
        category="chart",
        visual_type="pivotTable",
        x=0,
        y=0,
        width=640,
        height=360,
        title="Left",
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    right = _visual(
        category="chart",
        visual_type="pivotTable",
        x=640,
        y=0,
        width=640,
        height=360,
        title="Right",
        bindings=[_binding("Values", "On Time", "batch_num", display_name="Batch")],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(left, right, page_width=1280, page_height=720),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm"), _plain_binding("On Time", "batch_num")],
    )

    by_title = {w["title"]: w for w in widgets}
    assert by_title["Left"]["pos"]["x"] == 0
    assert by_title["Right"]["pos"]["x"] == 6
    assert by_title["Left"]["pos"]["y"] == by_title["Right"]["pos"]["y"]


def test_a_page_with_nothing_confirmed_still_shows_its_divider_not_silent_disappearance() -> None:
    """Real reported bug: a report page whose only chart's measure never got
    confirmed produced ZERO widgets for that whole page — no divider, no
    placeholder, nothing — reading as "this page's data vanished" rather
    than "nothing on it is confirmed yet". The divider must always show for
    a multi-page report, plus one explicit status note when the page truly
    has nothing live."""
    empty_page_visual = _visual(
        category="chart",
        visual_type="pivotTable",
        title="Unconfirmed Chart",
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    working_page_visual = _visual(
        category="chart",
        visual_type="pivotTable",
        title="Working Chart",
        bindings=[_binding("Values", "UD", "batch_num", display_name="Batch")],
    )
    layout_state = {
        "pages": [
            {"display_name": "Empty Page", "width": 1280, "height": 720, "visuals": [empty_page_visual]},
            {"display_name": "Working Page", "width": 1280, "height": 720, "visuals": [working_page_visual]},
        ]
    }
    widgets = build_visual_widgets(
        layout_state=layout_state,
        table_mappings=[_table_mapping("On Time"), _table_mapping("UD")],
        measure_mappings=[_plain_binding("UD", "batch_num")],  # On Time's brand_nm never confirmed
    )

    dividers = {w["title"]: w for w in widgets if w["kind"] == "note" and w["title"] in {"Empty Page", "Working Page"}}
    assert "Empty Page" in dividers
    assert "Working Page" in dividers
    assert any(w["kind"] == "bridgeTable" and w["title"] == "Working Chart" for w in widgets)
    assert not any(w["title"] == "Unconfirmed Chart" for w in widgets)


def test_build_dashboard_payload_wraps_widgets_with_their_final_positions() -> None:
    """Widgets already carry their final pos (mirroring the report, or
    auto-arranged in the no-layout fallback) — build_dashboard_payload just
    wraps them, it doesn't re-lay them out."""
    widgets = [{"id": "w_1", "kind": "note", "pos": {"x": 0, "y": 0, "w": 6, "h": 2}, "title": "T", "markdown": "M"}]

    payload = build_dashboard_payload(report_title="Report", widgets=widgets)

    assert payload == {"widgets": widgets}


def test_multi_page_reports_stack_pages_vertically_with_a_divider() -> None:
    page1_visual = _visual(
        category="chart",
        visual_type="pivotTable",
        x=0,
        y=0,
        width=640,
        height=360,
        title="P1 Table",
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    page2_visual = _visual(
        category="chart",
        visual_type="pivotTable",
        x=0,
        y=0,
        width=640,
        height=360,
        title="P2 Table",
        bindings=[_binding("Values", "Batch Detail", "batch_num", display_name="Batch")],
    )

    layout_state = {
        "pages": [
            {"display_name": "Overview", "width": 1280, "height": 720, "visuals": [page1_visual]},
            {"display_name": "Details", "width": 1280, "height": 720, "visuals": [page2_visual]},
        ]
    }
    widgets = build_visual_widgets(
        layout_state=layout_state,
        table_mappings=[_table_mapping("On Time"), _table_mapping("Batch Detail")],
        measure_mappings=[_plain_binding("On Time", "brand_nm"), _plain_binding("Batch Detail", "batch_num")],
    )

    kinds = [w["kind"] for w in widgets]
    assert kinds.count("note") == 2  # one page-title divider per page
    dividers = [w for w in widgets if w["kind"] == "note"]
    assert {d["title"] for d in dividers} == {"Overview", "Details"}
    tables = [w for w in widgets if w["kind"] == "bridgeTable"]
    assert len(tables) == 2
    # the second page's content must sit below the first page's, not overlap it
    p1_table = next(w for w in tables if w["title"] == "P1 Table")
    p2_table = next(w for w in tables if w["title"] == "P2 Table")
    assert p2_table["pos"]["y"] > p1_table["pos"]["y"]


def test_every_widget_names_the_report_page_it_came_from() -> None:
    """The dashboard's page selector groups on `page`; without it the frontend
    has to re-derive the grouping from the divider notes."""
    page1_visual = _visual(
        category="chart",
        visual_type="pivotTable",
        title="P1 Table",
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    unconfirmed_visual = _visual(
        category="chart",
        visual_type="pivotTable",
        title="Unconfirmed",
        bindings=[_binding("Values", "Batch Detail", "batch_num", display_name="Batch")],
    )

    layout_state = {
        "pages": [
            {"display_name": "Overview", "width": 1280, "height": 720, "visuals": [page1_visual]},
            {"display_name": "Details", "width": 1280, "height": 720, "visuals": [unconfirmed_visual]},
        ]
    }
    widgets = build_visual_widgets(
        layout_state=layout_state,
        table_mappings=[_table_mapping("On Time"), _table_mapping("Batch Detail")],
        measure_mappings=[_plain_binding("On Time", "brand_nm")],
    )

    assert all(w.get("page") for w in widgets)
    assert next(w for w in widgets if w["title"] == "P1 Table")["page"] == "Overview"
    # the divider and the "nothing live yet" note both belong to their page
    assert {w["page"] for w in widgets if w["kind"] == "note"} == {"Overview", "Details"}
    assert next(w for w in widgets if w["title"] == "Nothing live yet")["page"] == "Details"


def test_ranking_shaped_charts_order_by_value_desc_but_line_charts_keep_category_order() -> None:
    """Real reported bug ("Where is the graph?" follow-up): a per-batch
    column chart over a ~45K-batch table has no order set, so the fetch's
    ORDER-BY-category default LIMIT-200s the first 200 batch numbers
    alphabetically — an arbitrary slice — instead of the top offenders the
    original report showed. Ranking-shaped charts must order by the
    aggregated value; line/area charts keep category order (their x axis is
    a sequence, usually time)."""

    def chart(visual_type: str, title: str) -> dict:
        return _visual(
            category="chart",
            visual_type=visual_type,
            title=title,
            bindings=[
                _binding("Category", "On Time", "batch_num", display_name="Batch"),
                _binding("Y", "On Time", "Days Late", display_name="Days Late", is_measure=True),
            ],
        )

    widgets = build_visual_widgets(
        layout_state=_layout(chart("clusteredColumnChart", "Ranked"), chart("lineChart", "Trend")),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[
            _plain_binding("On Time", "batch_num"),
            _aggregate_binding(
                "On Time",
                "Days Late",
                resolved_column="event_actual_dt",
                sql_expression="MAX(days_late::numeric)",
            ),
        ],
    )

    by_title = {w["title"]: w for w in widgets}
    assert by_title["Ranked"]["order"] == "value desc"
    assert "order" not in by_title["Trend"]


def test_fully_empty_grid_rows_are_compacted_away() -> None:
    """Real reported bug: position-mirroring reserves every page's full row
    span, so when most of a page's visuals are dropped (slicers, unconfirmed
    pivots/cards), the survivors keep their original offsets and the dropped
    visuals' rows remain as dead whitespace — one real ingested page had a
    7-row blank band above its sole surviving table. Fully-empty rows are
    deleted; relative order, side-by-side pairing, and heights survive."""
    bottom_only = _visual(
        category="table",
        title="Survivor",
        x=0,
        y=560,
        width=1280,
        height=160,
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    widgets = build_visual_widgets(
        layout_state=_layout(bottom_only, page_width=1280, page_height=720),
        table_mappings=[_table_mapping("On Time")],
        measure_mappings=[_plain_binding("On Time", "brand_nm")],
    )

    assert len(widgets) == 1
    assert widgets[0]["pos"]["y"] == 0  # not stranded 7 rows down a single-page dashboard


def test_compaction_preserves_page_order_and_dividers_across_pages() -> None:
    p1 = _visual(
        category="table",
        title="P1",
        x=0,
        y=600,
        width=1280,
        height=120,
        bindings=[_binding("Values", "On Time", "brand_nm", display_name="Brand")],
    )
    p2 = _visual(
        category="table",
        title="P2",
        x=0,
        y=600,
        width=1280,
        height=120,
        bindings=[_binding("Values", "UD", "batch_num", display_name="Batch")],
    )
    layout_state = {
        "pages": [
            {"display_name": "One", "width": 1280, "height": 720, "visuals": [p1]},
            {"display_name": "Two", "width": 1280, "height": 720, "visuals": [p2]},
        ]
    }
    widgets = build_visual_widgets(
        layout_state=layout_state,
        table_mappings=[_table_mapping("On Time"), _table_mapping("UD")],
        measure_mappings=[_plain_binding("On Time", "brand_nm"), _plain_binding("UD", "batch_num")],
    )

    ys = {w["title"]: w["pos"]["y"] for w in widgets}
    assert ys["One"] < ys["P1"] < ys["Two"] < ys["P2"]
    # every row in between is used — dividers are h=1, tables start right after
    assert ys["One"] == 0
    assert ys["P1"] == 1
    occupied_end = ys["P1"] + next(w for w in widgets if w["title"] == "P1")["pos"]["h"]
    assert ys["Two"] == occupied_end
