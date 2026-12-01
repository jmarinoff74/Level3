"""Canvas bridgeChart/bridgeTable/bridgeCard sections — Source Bridge
datasets as first-class canvas citizens. Data access is faked at the
chat_surface boundary (the one sanctioned pg_bridge_connector gateway);
what's under test is the section spec -> ChatKit widget translation and the
rejected-binding error surface (a rejected expression must say WHY, never
render as a silent 'no data')."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from central_reporting_agent import canvas_builder
from central_reporting_agent.bridge import chat_surface


@pytest.fixture(autouse=True)
def _no_cache(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("QUERY_CACHE_ENABLED", "false")
    monkeypatch.setenv("DATABASE_MODE", "sqlite")


def _fake_fetch(rows: list[dict[str, Any]], captured: dict[str, Any] | None = None):
    async def fetch(**kwargs: Any) -> chat_surface.DatasetFetchResult:
        if captured is not None:
            captured.update(kwargs)
        return chat_surface.DatasetFetchResult(columns=list(rows[0].keys()) if rows else [], rows=rows)

    return fetch


def test_bridge_chart_section_builds_a_chart_card(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        captured: dict[str, Any] = {}
        monkeypatch.setattr(
            chat_surface,
            "run_dataset_fetch",
            _fake_fetch(
                [{"glbl_brand_nm": "BRENTUXIMAB", "value": 12}, {"glbl_brand_nm": "IXAZOMIB", "value": 7}], captured
            ),
        )
        widget = await canvas_builder.build_canvas(
            [
                {
                    "kind": "bridgeChart",
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "chartType": "column",
                    "groupBy": "glbl_brand_nm",
                    "valueExpr": "COUNT(DISTINCT batch_num)",
                    "title": "Batches by brand",
                }
            ]
        )

        text = str(widget)
        assert "Batches by brand" in text
        assert "Chart" in text
        assert captured["group_by"] == "glbl_brand_nm"
        assert captured["value_expr"] == "COUNT(DISTINCT batch_num)"
        assert captured["schema_name"] == "po_adh"

    asyncio.run(run())


def test_bridge_table_section_applies_column_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(
            chat_surface,
            "run_dataset_fetch",
            _fake_fetch([{"batch_num": "b1", "days_late": 3}]),
        )
        widget = await canvas_builder.build_canvas(
            [
                {
                    "kind": "bridgeTable",
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "columns": ["batch_num", "days_late"],
                    "columnLabels": {"batch_num": "Batch number", "days_late": "Days Late"},
                }
            ]
        )

        text = str(widget)
        assert "Batch number" in text
        assert "Days Late" in text

    asyncio.run(run())


def test_bridge_card_section_shows_the_single_value(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(chat_surface, "run_dataset_fetch", _fake_fetch([{"value": 9.96}]))
        widget = await canvas_builder.build_canvas(
            [
                {
                    "kind": "bridgeCard",
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "valueExpr": "AVG(days_late)",
                    "title": "Avg days late",
                }
            ]
        )

        text = str(widget)
        assert "Avg days late" in text
        assert "9.96" in text

    asyncio.run(run())


def test_rejected_bridge_binding_surfaces_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        async def rejecting(**kwargs: Any):
            raise chat_surface.BridgeChatSurfaceError("column 'nope' is not a confirmed column")

        monkeypatch.setattr(chat_surface, "run_dataset_fetch", rejecting)
        widget = await canvas_builder.build_canvas(
            [
                {
                    "kind": "bridgeChart",
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "chartType": "column",
                    "groupBy": "nope",
                    "valueExpr": "MAX(nope)",
                }
            ]
        )

        text = str(widget)
        assert "Bridge query rejected" in text
        assert "not a confirmed column" in text

    asyncio.run(run())


def test_bridge_chart_without_required_bindings_degrades_to_no_data(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        called = False

        async def fetch(**kwargs: Any):
            nonlocal called
            called = True
            return chat_surface.DatasetFetchResult(columns=[], rows=[])

        monkeypatch.setattr(chat_surface, "run_dataset_fetch", fetch)
        widget = await canvas_builder.build_canvas(
            [{"kind": "bridgeChart", "schema_name": "po_adh", "table": "txn_event_dtl_glbl"}]
        )

        assert "No matching data" in str(widget)
        assert called is False  # no query without a groupBy+valueExpr binding

    asyncio.run(run())


def _fake_pack(rows: list[dict[str, Any]], captured: dict[str, Any] | None = None):
    async def run_pack_cached(pack_id: str, *, basis: str = "orig", tolerance: int = 0, filters=None):
        if captured is not None:
            captured.update({"pack": pack_id, "basis": basis, "tolerance": tolerance, "filters": filters})
        return {"columns": list(rows[0].keys()) if rows else [], "rows": rows}

    return run_pack_cached


def test_pack_backed_chart_section_uses_the_curated_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        from central_reporting_agent.bridge.canvas import adherence_packs

        captured: dict[str, Any] = {}
        monkeypatch.setattr(
            adherence_packs,
            "run_pack_cached",
            _fake_pack([{"batch_num": "13049195", "value": 27}], captured),
        )
        widget = await canvas_builder.build_canvas(
            [
                {
                    "kind": "bridgeChart",
                    "pack": "md_days_late_chart",
                    "groupBy": "batch_num",
                    "basis": "upd",
                    "tolerance": 5,
                    "filters": [{"column": "batch_num", "value": "13049195"}],
                    "title": "Days late per batch",
                }
            ]
        )
        assert "Days late per batch" in str(widget)
        assert captured["pack"] == "md_days_late_chart"
        assert captured["basis"] == "upd"
        assert captured["tolerance"] == 5
        assert captured["filters"] == [{"column": "batch_num", "value": "13049195"}]

    asyncio.run(run())


def test_pack_backed_card_and_table_sections_render(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        from central_reporting_agent.bridge.canvas import adherence_packs

        monkeypatch.setattr(
            adherence_packs,
            "run_pack_cached",
            _fake_pack([{"value": 43.4, "on_time_count": 4883, "total_count": 11247}]),
        )
        card = await canvas_builder.build_canvas(
            [{"kind": "bridgeCard", "pack": "md_on_time_pct_card", "title": "On-time %"}]
        )
        assert "43.4" in str(card)

        monkeypatch.setattr(
            adherence_packs,
            "run_pack_cached",
            _fake_pack([{"batch_no": "13049195", "days_late": 27, "status": "Pending"}]),
        )
        table = await canvas_builder.build_canvas(
            [{"kind": "bridgeTable", "pack": "md_delivery_detail", "title": "Delivery detail"}]
        )
        text = str(table)
        assert "Delivery detail" in text and "13049195" in text

    asyncio.run(run())


def test_pack_backed_section_surfaces_a_bad_pack_id(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        widget = await canvas_builder.build_canvas(
            [{"kind": "bridgeChart", "pack": "not_a_pack", "groupBy": "batch_num"}]
        )
        assert "Bridge query rejected" in str(widget)
        assert "not_a_pack" in str(widget)

    asyncio.run(run())
