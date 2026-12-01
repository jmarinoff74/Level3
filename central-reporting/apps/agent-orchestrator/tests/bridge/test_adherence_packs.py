"""Canvas widget-tree shaping for the curated PO-adherence measure packs —
the ingest-time curation that swaps in a full replica widget set for a
recognized Pred Overview report. The pack SQL itself is covered by
platform-core's test_po_adherence_packs.py (this module just re-exports it);
these tests only cover the widget-tree shape."""

from __future__ import annotations

from central_reporting_agent.bridge.canvas.adherence_packs import (
    curated_pred_overview_widgets,
    pack_ids,
)


def _layout(*page_names: str) -> dict:
    return {"pages": [{"display_name": n, "visuals": []} for n in page_names]}


_EVENTS_MAPPING = [{"field_id": "UD", "resolved_schema": "po_adh", "resolved_table": "txn_event_dtl_glbl"}]


def test_curation_requires_the_traced_event_table() -> None:
    other = [{"field_id": "X", "resolved_schema": "sales", "resolved_table": "orders"}]
    assert curated_pred_overview_widgets(layout_state=_layout("LTFF - Usage Decision"), table_mappings=other) is None


def test_curation_builds_full_replica_per_recognized_page() -> None:
    widgets = curated_pred_overview_widgets(
        layout_state=_layout("LTFF - Material Delivered on Time", "LTFF - Usage Decision", "Other page"),
        table_mappings=_EVENTS_MAPPING,
    )
    assert widgets is not None
    kinds = [w["kind"] for w in widgets]
    # Two recognized pages x (divider, matrix, card, chart, detail); the
    # unrecognized page contributes nothing.
    assert kinds == ["note", "bridgeMatrix", "bridgeCard", "bridgeChart", "bridgeTable"] * 2
    matrix_md, matrix_ud = (w for w in widgets if w["kind"] == "bridgeMatrix")
    assert matrix_md["pack"] == "md_delivery_matrix"
    assert matrix_ud["pack"] == "ud_release_matrix"
    percent_rows = [m for w in (matrix_md, matrix_ud) for m in w["measures"] if m.get("percentOf")]
    assert len(percent_rows) == 2
    detail = next(w for w in widgets if w.get("pack") == "ud_release_detail")
    assert detail["colorRules"] == {"days_late": "lateness", "status": "status", "comments": "adherence"}
    # Every referenced pack must actually exist.
    for w in widgets:
        if w.get("pack"):
            assert w["pack"] in pack_ids()


def test_every_curated_widget_names_the_report_page_it_replicates() -> None:
    """The dashboard's page selector groups on `page`; without it the frontend
    has to re-derive the grouping from the divider notes."""
    widgets = curated_pred_overview_widgets(
        layout_state=_layout("LTFF - Material Delivered on Time", "LTFF - Usage Decision"),
        table_mappings=_EVENTS_MAPPING,
    )
    assert widgets is not None
    assert all(w.get("page") for w in widgets)
    by_page: dict[str, list[str]] = {}
    for w in widgets:
        by_page.setdefault(w["page"], []).append(w["kind"])
    assert by_page == {
        "LTFF - Material Delivered on Time": ["note", "bridgeMatrix", "bridgeCard", "bridgeChart", "bridgeTable"],
        "LTFF - Usage Decision": ["note", "bridgeMatrix", "bridgeCard", "bridgeChart", "bridgeTable"],
    }


def test_curation_returns_none_when_no_page_matches() -> None:
    assert curated_pred_overview_widgets(layout_state=_layout("Overview"), table_mappings=_EVENTS_MAPPING) is None
