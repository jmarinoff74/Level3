"""Canvas/dashboard widget-tree shaping for the curated PO-adherence measure
packs — the UI-rendering half of what used to be one file. The pack
registry, SQL, filters, caching, and execution now live in
``central_reporting_core.po_adherence_packs`` (platform-core), shared by
this module (dashboard/canvas widgets) AND
``central_reporting_mcp.po_adherence_server`` (the chat/voice agent's
``po_adh_measure_pack`` tool) — see docs/architecture/
persona-memory-data-model.md for why the split happened and where each
half lives.

Everything below is re-exported from the platform-core module so existing
callers (``bridge/routes.py``, ``canvas_builder.py``, ``main.py``,
``bridge/orchestrator.py``, ``claude_chat_provider.py``, ``agent_definition.py``)
need zero changes.
"""

from __future__ import annotations

from typing import Any
from functools import partial

from central_reporting_core import po_adherence_packs as _packs
from central_reporting_core.pg_bridge_connector import execute_agent_sql

from central_reporting_core.po_adherence_packs import (  # noqa: F401 — re-exported for existing call sites
    MATRIX_TOP_PLANTS as _MATRIX_TOP_PLANTS,
    MONTHS_BACK as _MONTHS_BACK,
    SCHEMA as _SCHEMA,
    AdherencePack,
    PackFilters,
    UnknownPackError,
    build_filters,
    pack_catalog,
    pack_ids,
    parse_pack_filters,
)

# The shared definitions have no access to the lineage connector. Bind the
# governed executor only inside Source Bridge, as required by ADR-0005.
run_pack = partial(_packs.run_pack, executor=execute_agent_sql)
run_pack_cached = partial(_packs.run_pack_cached, executor=execute_agent_sql)
warm_packs_forever = partial(_packs.warm_packs_forever, executor=execute_agent_sql)


def _widget_id() -> str:
    import uuid

    return "w_" + uuid.uuid4().hex[:16]


_UD_CHART_EXPR = "MAX(workdays_between(event_theor_dt, event_actual_dt)) FILTER (WHERE event_nm = 'qa_usage_decision')"
# Generic fallback bindings for the MD chart (used only while custom filter
# chips are active — the pack's fixed SQL can't carry a WHERE). Calendar
# days to match the pack; an approximation over all legs, since a scalar
# aggregate can't express the per-batch measuring-leg pick.
_MD_CHART_EXPR = "MAX(event_actual_dt - po_req_orig_dlvr_dt) FILTER (WHERE event_nm = 'material_delivered')"
_MD_CHART_EXPR_UPD = (
    "MAX(event_actual_dt - COALESCE(po_req_upd_dlvr_dt, po_req_orig_dlvr_dt)) "
    "FILTER (WHERE event_nm = 'material_delivered')"
)
# The card's own fallback binding (average, not the chart's per-batch max) —
# same columns, used only when a client renders the card without its pack.
_UD_CARD_EXPR = "AVG(workdays_between(event_theor_dt, event_actual_dt)) FILTER (WHERE event_nm = 'qa_usage_decision')"
_MD_CARD_EXPR = "AVG(event_actual_dt - po_req_orig_dlvr_dt) FILTER (WHERE event_nm = 'material_delivered')"

_UD_DETAIL_COLUMNS: list[tuple[str, str]] = [
    ("brand", "Brand"),
    ("stage", "Stage"),
    ("plant_name", "Plant Name"),
    ("material_number", "Material Number"),
    ("material_description", "Material Description"),
    ("batch_number", "Batch number"),
    ("ud_start_date", "UD Start Date"),
    ("ud_expected_end_date", "UD Expected End Date"),
    ("ud_actual_date", "UD Actual Date"),
    ("days_late", "Days Late"),
    ("status", "Status"),
    ("comments", "Comments"),
]
_MD_DETAIL_COLUMNS: list[tuple[str, str]] = [
    ("brand", "Brand"),
    ("material_no", "Material No"),
    ("material_description", "Material Description"),
    ("batch_no", "Batch No"),
    ("po_no", "PO No"),
    ("plant_id", "Plant ID"),
    ("plant_name", "Plant Name"),
    ("req_del_date", "Req Del Date"),
    ("actual_del_date", "Actual Del Date"),
    ("days_late", "Days Late"),
    ("status", "Status"),
    ("comments", "Comments"),
]
_DETAIL_COLOR_RULES = {"days_late": "lateness", "status": "status", "comments": "adherence"}


def _curated_page_widgets(*, kind: str, page_title: str, y: int) -> tuple[list[dict[str, Any]], int]:
    """One report page's curated widget set (divider, matrix + card, Days
    Late chart, detail grid), mirroring the original page's own visual order.
    ``kind`` is "ud" (Usage Decision / release) or "md" (Material Delivered).
    Returns (widgets, next_free_row)."""
    ud = kind == "ud"
    widgets: list[dict[str, Any]] = [
        {
            "id": _widget_id(),
            "kind": "note",
            "pos": {"x": 0, "y": y, "w": 12, "h": 1},
            "title": page_title,
            "markdown": f"Report page: **{page_title}**",
        },
        {
            "id": _widget_id(),
            "kind": "bridgeMatrix",
            "pos": {"x": 0, "y": y + 1, "w": 9, "h": 5},
            "title": "Released On Time" if ud else "Delivered On Time",
            "pack": "ud_release_matrix" if ud else "md_delivery_matrix",
            "caption": f"Top {_MATRIX_TOP_PLANTS} plants by volume · last {_MONTHS_BACK + 1} months · completed batches (source report's default)",
            "rowLabel": "Plant Name" if ud else "Plant",
            "measures": (
                [
                    {"key": "batches_to_be_released", "label": "Batches to be Released"},
                    {"key": "late_released", "label": "Late Released Batches"},
                    {"key": "on_time_released", "label": "On Time Released Batches"},
                    {
                        "key": "pct_on_time",
                        "label": "% Released On Time",
                        "percentOf": ["on_time_released", "late_released"],
                    },
                ]
                if ud
                else [
                    {"key": "total_batches", "label": "Total Batches"},
                    {"key": "late_batches", "label": "Late Batches"},
                    {"key": "on_time_batches", "label": "On Time Batches"},
                    {
                        "key": "pct_on_time",
                        "label": "% Batches Delivered On Time",
                        "percentOf": ["on_time_batches", "late_batches"],
                    },
                ]
            ),
        },
        {
            "id": _widget_id(),
            "kind": "bridgeCard",
            "pos": {"x": 9, "y": y + 1, "w": 3, "h": 2},
            "title": "Avg Days Late Per Batch",
            "schema_name": _SCHEMA,
            "table": "txn_event_dtl_glbl",
            "pack": "ud_avg_days_late_card" if ud else "md_avg_days_late_card",
            "caption": f"Completed only · last {_MONTHS_BACK + 1} months · early counts negative",
            "valueLabel": "Avg Days Late Per Batch",
        },
        {
            "id": _widget_id(),
            "kind": "bridgeChart",
            "pos": {"x": 0, "y": y + 6, "w": 12, "h": 4},
            # UD lateness is workdays (source M code); MD is calendar days
            # per the client's verified examples — titles say which.
            "title": "Days Late Per Batch (Workdays)" if ud else "Days Late Per Batch (Calendar Days)",
            "schema_name": _SCHEMA,
            "table": "txn_event_dtl_glbl",
            "chartType": "column",
            "groupBy": "batch_num",
            "groupByLabel": "Batch number",
            # The pack is the windowed variant (matches the matrices'
            # 18-month horizon); the raw binding stays as the fallback for
            # a renderer that doesn't know packs.
            "pack": "ud_days_late_chart" if ud else "md_days_late_chart",
            "caption": f"Top 200 batches by days late · last {_MONTHS_BACK + 1} months — the worst tail, not the population",
            "valueExpr": _UD_CHART_EXPR if ud else _MD_CHART_EXPR,
            # The updated-requested-date variant of the fallback binding —
            # the renderer swaps to it when the dashboard's Days Late basis
            # dropdown is on "Requested updated".
            **({} if ud else {"valueExprUpdated": _MD_CHART_EXPR_UPD}),
            "valueLabel": "Days Late",
            "order": "value desc",
            "limit": 200,
        },
        {
            "id": _widget_id(),
            "kind": "bridgeTable",
            "pos": {"x": 0, "y": y + 10, "w": 12, "h": 6},
            "title": "Usage Decision — batch detail" if ud else "Material Delivered — batch detail",
            "schema_name": _SCHEMA,
            "table": "txn_event_dtl_glbl",
            "pack": "ud_release_detail" if ud else "md_delivery_detail",
            "caption": f"Top 200 rows by days late · last {_MONTHS_BACK + 1} months",
            "columns": [c for c, _ in (_UD_DETAIL_COLUMNS if ud else _MD_DETAIL_COLUMNS)],
            "columnLabels": dict(_UD_DETAIL_COLUMNS if ud else _MD_DETAIL_COLUMNS),
            "colorRules": dict(_DETAIL_COLOR_RULES),
        },
    ]
    # `page` lets the dashboard's page selector group these without having to
    # re-derive the grouping from the divider note.
    return [{**w, "page": page_title} for w in widgets], y + 16


def quick_insert_bindings() -> dict[str, dict[str, Any]]:
    """The Order Adherence chart/card definitions the dashboard's +CHARTS
    menu offers, built from the same constants ``_curated_page_widgets``
    uses — so a frontend quick-insert and the curated replica can never
    disagree about a column name."""

    def binding(*, ud: bool) -> dict[str, Any]:
        return {
            "schemaName": _SCHEMA,
            "table": "txn_event_dtl_glbl",
            "groupBy": "batch_num",
            "groupByLabel": "Batch number",
            "chartTitle": "Days Late Per Batch (Workdays)" if ud else "Days Late Per Batch (Calendar Days)",
            "chartPack": "ud_days_late_chart" if ud else "md_days_late_chart",
            "chartValueExpr": _UD_CHART_EXPR if ud else _MD_CHART_EXPR,
            "chartCaption": f"Top 200 batches by days late · last {_MONTHS_BACK + 1} months — the worst tail, not the population",
            "cardTitle": "Avg Days Late Per Batch",
            "cardPack": "ud_avg_days_late_card" if ud else "md_avg_days_late_card",
            "cardValueExpr": _UD_CARD_EXPR if ud else _MD_CARD_EXPR,
            "cardCaption": f"Completed only · last {_MONTHS_BACK + 1} months · early counts negative",
            "detailTitle": "Usage Decision — batch detail" if ud else "Material Delivered — batch detail",
            "detailPack": "ud_release_detail" if ud else "md_delivery_detail",
            "detailCaption": f"Top 200 rows by days late · last {_MONTHS_BACK + 1} months",
            "detailColumns": [c for c, _ in (_UD_DETAIL_COLUMNS if ud else _MD_DETAIL_COLUMNS)],
            "detailColumnLabels": dict(_UD_DETAIL_COLUMNS if ud else _MD_DETAIL_COLUMNS),
            "detailColorRules": dict(_DETAIL_COLOR_RULES),
        }

    return {"release": binding(ud=True), "delivery": binding(ud=False)}


def curated_pred_overview_widgets(
    *, layout_state: dict[str, Any] | None, table_mappings: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """The full curated replica widget set for a PO-adherence "Pred
    Overview"-family report, or ``None`` when this report isn't one (wrong
    source table, or no recognizable pages) — the caller then keeps the
    generic ``build_visual_widgets`` output. Matching is deliberately
    narrow: the session must have actually traced to
    ``po_adh.txn_event_dtl_glbl`` AND the parsed layout must contain a
    Usage-Decision and/or Material-Delivered page."""
    mapped_to_events = any(
        m.get("resolved_schema") == _SCHEMA and m.get("resolved_table") == "txn_event_dtl_glbl" for m in table_mappings
    )
    if not mapped_to_events:
        return None

    pages = (layout_state or {}).get("pages") or []
    widgets: list[dict[str, Any]] = []
    y = 0
    for page in pages:
        name = str(page.get("display_name") or "")
        lowered = name.lower()
        if "usage decision" in lowered:
            page_widgets, y = _curated_page_widgets(kind="ud", page_title=name, y=y)
        elif "material deliver" in lowered:
            page_widgets, y = _curated_page_widgets(kind="md", page_title=name, y=y)
        else:
            continue
        widgets.extend(page_widgets)
    return widgets or None
